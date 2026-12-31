"use client";

import { useState } from "react";

import { Pill } from "@/components/ui";
import { con } from "@/lib/console";

const LABEL: Record<string, string> = { check_digits: "Check digits", expiry_date: "Expiry date", date_of_birth: "Date of birth", surname: "Surname", given_names: "First names", initials: "Initials" };
const RESULT: Record<string, [string, string | undefined]> = { agrees: ["Agrees", "good"], look_again: ["Look again", "warn"], not_compared: ["Not compared", undefined] };

/** Helps the reviewer compare what is printed on a document. Nothing typed here is kept, and nothing is decided. */
export default function ReviewAids({ reviewId, documentType }: { reviewId: string; documentType: string }) {
  const licence = documentType === "driving_licence";
  const [text, setText] = useState("");
  const [surname, setSurname] = useState("");
  const [given, setGiven] = useState("");
  const [found, setFound] = useState<Record<string, string> | null>(null);
  const [error, setError] = useState("");
  const [saved, setSaved] = useState("");

  async function send(body: Record<string, unknown>): Promise<Record<string, string> | null> {
    setError("");
    try { return (await con<{ findings: Record<string, string> }>(`/reviews/${reviewId}/aids`, body)).findings; }
    catch (e) { setError((e as Error).message); return null; }
  }
  const compare = async () => {
    setFound(null);
    setFound(await send({ kind: licence ? "driver_number" : "machine_lines", text, surname, given_names: given }));
  };
  const official = async (agreed: boolean) => { if (await send({ kind: "licence_service", agreed })) setSaved(agreed ? "Agreed" : "Did not agree"); };

  return (
    <section className="panel" aria-labelledby="aids-h">
      <h2 id="aids-h">Compare the text</h2>
      <p className="muted" style={{ marginTop: 0 }}>{licence ? "Agreement doesn\u2019t prove a licence is real: anyone can work out this number." : "Right check digits don\u2019t prove a document is real: anyone can calculate them."}</p>
      <label htmlFor="aid-surname">Surname as printed</label>
      <input id="aid-surname" type="text" autoComplete="off" value={surname} onChange={(e) => setSurname(e.target.value)} />
      <label htmlFor="aid-given">First names as printed</label>
      <input id="aid-given" type="text" autoComplete="off" value={given} onChange={(e) => setGiven(e.target.value)} />
      <label htmlFor="aid-text">{licence ? "Driver number (field 5)" : "Lines at the bottom or back"}</label>
      {licence
        ? <input id="aid-text" type="text" autoComplete="off" spellCheck={false} maxLength={24} value={text} onChange={(e) => setText(e.target.value)} />
        : <textarea id="aid-text" autoComplete="off" spellCheck={false} maxLength={120} className="lines" value={text} onChange={(e) => setText(e.target.value)} />}
      <button className="btn secondary" style={{ marginTop: 12 }} disabled={!text.trim()} onClick={compare}>Compare</button>
      {error && <p className="field-error" role="alert">{error}</p>}
      <div role="status">
        {found && (
          <div className="list" style={{ marginTop: 12 }}>
            {Object.entries(found).map(([k, v]) => (
              <div className="row" key={k}><span className="grow">{LABEL[k] ?? k}</span><Pill tone={RESULT[v]?.[1]}>{RESULT[v]?.[0] ?? v}</Pill></div>
            ))}
          </div>
        )}
      </div>
      {licence && (
        <div className="note" style={{ marginTop: 16 }}>
          <strong>Optional: official record</strong>
          With a check code from the holder, open <a href="https://www.gov.uk/check-driving-licence" target="_blank" rel="noreferrer">GOV.UK</a>. Ignore penalty points and vehicles.
          <div className="btnrow" style={{ marginTop: 10 }}>
            <button className="btn secondary" onClick={() => official(true)}>Agreed</button>
            <button className="btn secondary" onClick={() => official(false)}>Did not agree</button>
          </div>
          <p role="status" className="muted" style={{ marginBottom: 0 }}>{saved && `Recorded: ${saved}`}</p>
        </div>
      )}
    </section>
  );
}
