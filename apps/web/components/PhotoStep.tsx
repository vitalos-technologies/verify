"use client";

// Check by hand: the applicant takes or chooses each photo, looks at it, and sends it. Photos are made smaller and
// written again in the browser, which also drops hidden data such as the place; the server does the same once more.

import { Check } from "lucide-react";
import { type RefObject, useEffect, useRef, useState } from "react";

import { ApiFailure, type ApplicantView, call } from "@/lib/api";

const MAX_SIDE = 2400;
const TITLE: Record<string, string> = { document_front: "Front of your document", document_back: "Back of your document", selfie: "Your face" };
const HINT: Record<string, string> = { document_front: "All four corners, no glare.", document_back: "All four corners, no glare.", selfie: "Look at the camera, in good light." };

async function prepare(file: File): Promise<{ blob: Blob; preview: string }> {
  const bitmap = await createImageBitmap(file);
  const scale = Math.min(1, MAX_SIDE / Math.max(bitmap.width, bitmap.height));
  const canvas = document.createElement("canvas");
  canvas.width = Math.round(bitmap.width * scale);
  canvas.height = Math.round(bitmap.height * scale);
  canvas.getContext("2d")!.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
  bitmap.close();
  const blob = await new Promise<Blob | null>((done) => canvas.toBlob(done, "image/jpeg", 0.9));
  if (!blob) throw new Error("no image");
  return { blob, preview: canvas.toDataURL("image/jpeg", 0.7) };
}

export default function PhotoStep({ view, heading, busy, run, onProblem, onStep, onSent }: {
  view: ApplicantView; heading: RefObject<HTMLHeadingElement | null>; busy: boolean;
  run: (fn: () => Promise<void>) => Promise<void>; onProblem: (message: string) => void; onStep: () => void;
  onSent: (v: ApplicantView) => void;
}) {
  const needed = view.photos_needed ?? [];
  const [have, setHave] = useState<string[]>(view.photos_received ?? []);
  const [again, setAgain] = useState<string | null>(null);
  const [photo, setPhoto] = useState<{ blob: Blob; preview: string } | null>(null);
  const camera = useRef<HTMLInputElement>(null);
  const files = useRef<HTMLInputElement>(null);
  const kind = again ?? needed.find((k) => !have.includes(k)) ?? null;
  const front = view.document.type === "passport" ? "Photo page of your passport" : TITLE.document_front;
  const title = (k: string) => (k === "document_front" ? front : TITLE[k]);
  const screen = `${kind}-${photo ? "look" : "take"}`;
  useEffect(() => { heading.current?.focus(); onStep(); }, [screen]); // eslint-disable-line react-hooks/exhaustive-deps

  // The same open attempt is returned every time, so a reload or another device continues with the photos already here.
  const attempt = async () => (await call<{ attempt_id: string }>("/applicant/attempts", { method: "POST" })).attempt_id;

  const choose = (file: File | undefined) => run(async () => {
    if (!file) return;
    try { setPhoto(await prepare(file)); } catch { onProblem("Use a JPEG or PNG photo."); }
  });
  const use = () => run(async () => {
    const res = await fetch(`/applicant/attempts/${await attempt()}/photos/${kind}`, { method: "PUT", body: photo!.blob, credentials: "same-origin" })
      .catch(() => { throw new ApiFailure(0, "offline", "Connection lost. Try again."); });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new ApiFailure(res.status, data.code ?? "error", data.message ?? "Something went wrong. Please try again.");
    setHave(data.photos_received); setAgain(null); setPhoto(null);
  });
  const send = () => run(async () => {
    onSent(await call<ApplicantView>(`/applicant/attempts/${await attempt()}/submitted`, { method: "POST" }));
  });

  if (!kind) return (<>
    <h1 ref={heading} tabIndex={-1}>Send your photos</h1>
    <p className="lead">A person will check them.</p>
    <ul className="items">
      {needed.map((k) => (
        <li key={k}><Check size={22} aria-hidden /> <span style={{ flex: 1 }}>{title(k)}</span>
          <button className="linkbtn" onClick={() => setAgain(k)} aria-label={`Change: ${title(k)}`}>Change</button></li>
      ))}
    </ul>
    <div className="actions"><button className="btn" onClick={send} disabled={busy}>Send</button></div>
  </>);

  if (photo) return (<>
    <h1 ref={heading} tabIndex={-1}>Is it clear?</h1>
    <p className="lead">{kind === "selfie" ? "Your whole face, in focus." : "Every word readable."}</p>
    {/* eslint-disable-next-line @next/next/no-img-element */}
    <img className="shot" src={photo.preview} alt={`Your photo: ${title(kind)}`} />
    <div className="actions">
      <button className="btn" onClick={use} disabled={busy}>Use this photo</button>
      <button className="btn secondary" onClick={() => setPhoto(null)} disabled={busy}>Take again</button>
    </div>
  </>);

  const pick = (input: HTMLInputElement) => { const f = input.files?.[0]; input.value = ""; void choose(f); };
  return (<>
    <h1 ref={heading} tabIndex={-1}>{title(kind)}</h1>
    <p className="lead">{HINT[kind]}</p>
    {/* On a phone the first input opens the camera; on a computer both open the file chooser. */}
    <input ref={camera} type="file" accept="image/jpeg,image/png" capture={kind === "selfie" ? "user" : "environment"} hidden data-testid="camera" onChange={(e) => pick(e.target)} />
    <input ref={files} type="file" accept="image/jpeg,image/png" hidden data-testid="file" onChange={(e) => pick(e.target)} />
    <div className="actions">
      <button className="btn" onClick={() => camera.current?.click()} disabled={busy}>Take photo</button>
      <button className="btn secondary" onClick={() => files.current?.click()} disabled={busy}>Choose a file</button>
    </div>
  </>);
}
