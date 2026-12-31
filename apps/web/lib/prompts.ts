// The service picks these at random for every attempt, so that photos cannot be prepared long before.
export type Prompt = { code: string; value?: number };

export function promptText(p: Prompt | undefined | null): string | null {
  switch (p?.code) {
    case "tilt_left": return "Tilt the left side towards you.";
    case "tilt_right": return "Tilt the right side towards you.";
    case "tilt_top": return "Tilt the top towards you.";
    case "tilt_bottom": return "Tilt the bottom towards you.";
    case "paper_number": return `Hold up a paper with the number ${p.value}.`;
    case "fingers": return p.value === 1 ? "Hold up 1 finger next to your face." : `Hold up ${p.value} fingers next to your face.`;
    default: return null;
  }
}
