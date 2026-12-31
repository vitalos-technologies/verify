"use client";

// Check by hand: each photo is taken here, during the check, with a request that changes every time. There is no file
// chooser, because an earlier photo must not be used. A browser cannot prove that; the reviewer is told so.

import { Check } from "lucide-react";
import { type RefObject, useCallback, useEffect, useRef, useState } from "react";

import { ApiFailure, type ApplicantView, call } from "@/lib/api";
import { type Prompt, promptText } from "@/lib/prompts";

const MAX_SIDE = 2400;
const TITLE: Record<string, string> = { document_front: "Front of your document", document_tilted: "The same side, tilted", document_back: "Back of your document", selfie: "Your face" };
const HINT: Record<string, string> = { document_front: "Lay it flat. All four corners, no glare.", document_tilted: "This shows how the light moves on it.", document_back: "Lay it flat. All four corners, no glare.", selfie: "Good light, nothing over your face." };
const LOOK: Record<string, string> = { document_front: "Every word readable.", document_tilted: "The whole document, tilted.", document_back: "Every word readable.", selfie: "Your whole face, in focus." };

type Attempt = { attempt_id: string; prompts?: Record<string, Prompt> };

export default function PhotoStep({ view, heading, busy, run, onProblem, onStep, onSent }: {
  view: ApplicantView; heading: RefObject<HTMLHeadingElement | null>; busy: boolean;
  run: (fn: () => Promise<void>) => Promise<void>; onProblem: (message: string) => void; onStep: () => void;
  onSent: (v: ApplicantView) => void;
}) {
  const needed = view.photos_needed ?? [];
  const [have, setHave] = useState<string[]>(view.photos_received ?? []);
  const [again, setAgain] = useState<string | null>(null);
  const [attempt, setAttempt] = useState<Attempt | null>(null);
  const [live, setLive] = useState(false);
  const [blocked, setBlocked] = useState(false);
  const [photo, setPhoto] = useState<{ blob: Blob; preview: string } | null>(null);
  const video = useRef<HTMLVideoElement>(null);
  const stream = useRef<MediaStream | null>(null);
  const kind = again ?? needed.find((k) => !have.includes(k)) ?? null;
  const title = (k: string) => (k === "document_front" && view.document.type === "passport" ? "Photo page of your passport" : TITLE[k]);
  const screen = `${kind}-${photo ? "look" : live ? "live" : "ready"}`;
  useEffect(() => { heading.current?.focus(); onStep(); }, [screen]); // eslint-disable-line react-hooks/exhaustive-deps

  const stop = useCallback(() => { stream.current?.getTracks().forEach((t) => t.stop()); stream.current = null; setLive(false); }, []);
  useEffect(() => stop, [stop]); // the camera light goes off when this page is left
  useEffect(() => { if (live && video.current && stream.current) video.current.srcObject = stream.current; }, [live]);

  // The same open attempt is returned every time, so a reload or another device continues with the photos already here.
  const start = async () => {
    const a = await call<Attempt>("/applicant/attempts", { method: "POST" });
    setAttempt(a);
    return a;
  };
  const openCamera = () => run(async () => {
    await start();
    try {
      if (!navigator.mediaDevices?.getUserMedia) throw new Error("unsupported");
      stream.current = await navigator.mediaDevices.getUserMedia({ audio: false,
        video: { facingMode: kind === "selfie" ? "user" : "environment", width: { ideal: 2560 }, height: { ideal: 1440 } } });
      setBlocked(false);
      setLive(true);
    } catch { setBlocked(true); }
  });
  const take = () => run(async () => {
    const v = video.current;
    if (!v?.videoWidth) { onProblem("The camera is still starting. Try again."); return; }
    const scale = Math.min(1, MAX_SIDE / Math.max(v.videoWidth, v.videoHeight));
    const canvas = document.createElement("canvas");
    canvas.width = Math.round(v.videoWidth * scale);
    canvas.height = Math.round(v.videoHeight * scale);
    canvas.getContext("2d")!.drawImage(v, 0, 0, canvas.width, canvas.height);
    const blob = await new Promise<Blob | null>((done) => canvas.toBlob(done, "image/jpeg", 0.92));
    if (!blob) { onProblem("That didn't work. Take it again."); return; }
    stop();
    setPhoto({ blob, preview: canvas.toDataURL("image/jpeg", 0.7) });
  });
  const use = () => run(async () => {
    const { attempt_id } = attempt ?? await start();
    const upload = () => fetch(`/applicant/attempts/${attempt_id}/photos/${kind}`, { method: "PUT", body: photo!.blob, credentials: "same-origin" })
      .catch(() => { throw new ApiFailure(0, "offline", "Connection lost. Try again."); });
    let res = await upload();
    for (let tries = 0; res.status === 503 && tries < 3; tries++) { // busy: wait and send the same photo again
      await new Promise((r) => setTimeout(r, 4000));
      res = await upload();
    }
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new ApiFailure(res.status, data.code ?? "error", data.message ?? "Something went wrong. Please try again.");
    setHave(data.photos_received); setAgain(null); setPhoto(null);
  });
  const send = () => run(async () => {
    const { attempt_id } = attempt ?? await start();
    onSent(await call<ApplicantView>(`/applicant/attempts/${attempt_id}/submitted`, { method: "POST" }));
  });

  if (!kind) return (<>
    <h1 ref={heading} tabIndex={-1}>Send your photos</h1>
    <p className="lead">A person will check them.</p>
    <ul className="items">
      {needed.map((k) => (
        <li key={k}><Check size={22} aria-hidden /> <span style={{ flex: 1 }}>{title(k)}</span>
          <button className="linkbtn" onClick={() => setAgain(k)} aria-label={`Take again: ${title(k)}`}>Take again</button></li>
      ))}
    </ul>
    <div className="actions"><button className="btn" onClick={send} disabled={busy}>Send</button></div>
  </>);

  if (photo) return (<>
    <h1 ref={heading} tabIndex={-1}>Is it clear?</h1>
    <p className="lead">{LOOK[kind]}</p>
    {/* eslint-disable-next-line @next/next/no-img-element */}
    <img className="shot" src={photo.preview} alt={`Your photo: ${title(kind)}`} />
    <div className="actions">
      <button className="btn" onClick={use} disabled={busy}>Use this photo</button>
      <button className="btn secondary" onClick={() => { setPhoto(null); void openCamera(); }} disabled={busy}>Take again</button>
    </div>
  </>);

  if (live) return (<>
    <h1 ref={heading} tabIndex={-1}>{promptText(attempt?.prompts?.[kind]) ?? title(kind)}</h1>
    <video ref={video} className="shot" style={{ marginTop: 16 }} autoPlay playsInline muted aria-label="Camera picture" />
    <div className="actions"><button className="btn" onClick={take} disabled={busy}>Take photo</button></div>
  </>);

  return (<>
    <h1 ref={heading} tabIndex={-1}>{title(kind)}</h1>
    <p className="lead">{HINT[kind]}</p>
    {blocked && (
      <div className="note" role="region" aria-labelledby="no-camera">
        <strong id="no-camera">No camera available</strong>
        Not an issue with your identity. Allow camera access or use your phone.
      </div>
    )}
    <div className="actions"><button className="btn" onClick={openCamera} disabled={busy}>Open camera</button></div>
  </>);
}
