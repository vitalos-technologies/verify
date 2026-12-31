"use client";

import { useState } from "react";

const QUESTIONS: [string, (age: number) => string][] = [
  ["document_looks_genuine", () => "Does the document look genuine?"],
  ["document_not_expired", () => "Is it still valid today?"],
  ["same_face", () => "Is it the same face?"],
  ["photos_as_asked", () => "Do the photos show what was asked?"],
  ["date_of_birth_match", () => "Does the date of birth match?"],
  ["minimum_age", (age) => `Is the person ${age} or over?`],
];
const ANSWERS = [["yes", "Yes"], ["no", "No"], ["cannot_tell", "Can\u2019t tell"]];

export type ByHandBody = { answers: Record<string, string>; outcome: string; reason: string };

/** The reviewer's answers for a check by hand. They become the checks themselves, marked as made by a person. */
export default function ByHandForm({ minimumAge, appeal = false, onSave }: { minimumAge: number; appeal?: boolean; onSave: (b: ByHandBody) => void }) {
  const [answers, setAnswers] = useState<Record<string, string>>({});
  const [outcome, setOutcome] = useState("");
  const [reason, setReason] = useState("");
  const complete = QUESTIONS.every(([k]) => answers[k]);
  const allYes = QUESTIONS.every(([k]) => answers[k] === "yes");
  const chosen = outcome === "approved" && !allYes ? "" : outcome;
  return (<>
    <p className="note"><strong>What this check can&apos;t do</strong>It doesn&apos;t reliably spot a good forgery, a photo of a photo, an old photo or a borrowed document.</p>
    {QUESTIONS.map(([k, text]) => (
      <fieldset key={k}>
        <legend>{text(minimumAge)}</legend>
        <div className="answers">
          {ANSWERS.map(([v, l]) => (
            <label key={v} className="check" htmlFor={`${k}-${v}`}>
              <input type="radio" id={`${k}-${v}`} name={k} checked={answers[k] === v} onChange={() => setAnswers({ ...answers, [k]: v })} /><span>{l}</span>
            </label>
          ))}
        </div>
      </fieldset>
    ))}
    <fieldset>
      <legend>Outcome</legend>
      {[["approved", "Approve"], ["declined", "Decline"], ["action_required", "Ask for new photos"]].filter(([v]) => !appeal || v !== "action_required").map(([v, l]) => (
        <label key={v} className="check" htmlFor={`bh-${v}`}>
          <input type="radio" id={`bh-${v}`} name="by-hand-outcome" checked={chosen === v} disabled={v === "approved" && !allYes} onChange={() => setOutcome(v)} /><span>{l}</span>
        </label>
      ))}
    </fieldset>
    <label htmlFor="bh-reason">Reason</label>
    <textarea id="bh-reason" value={reason} onChange={(e) => setReason(e.target.value)} />
    <button className="btn block" disabled={!complete || !chosen || reason.trim().length < 10} onClick={() => onSave({ answers, outcome: chosen, reason })}>Record answers</button>
  </>);
}
