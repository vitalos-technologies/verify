# Design note: stronger checks for passports and driving licences

31 December 2026. **Nothing here is built.** It says what could follow the check by hand, what each step needs, and what we will not claim. "Read" means that the page was opened that day; "not confirmed" means that it was not.

The yardstick is GOV.UK's [How to prove and verify someone's identity](https://www.gov.uk/government/publications/how-to-check-someones-identity-1-0) (GPG 45), version 1.0, read as a pre-release. Verify is not certified against it, and this note is no claim that it meets it.

## Where the check by hand stands

| Guidance (read) | Check by hand |
|---|---|
| 6.2.2.f: the picture is taken during the check; no earlier upload | The page only offers the camera and asks for something different each time. A browser can't prove it: somebody with the skill can feed it another picture |
| 6.2.2.g: compare security features with official templates | The reviewer's job. We supply no templates |
| 6.2.2.i and 9.2.2.b: the reviewer is trained by a specialist in false documents and in impostors, again every three years | **Not in place.** The owner arranges it |
| 9.2.2.a: the person is present, and the picture was not replayed or injected | Not shown. There is no liveness check |

## (a) Reading the passport's chip

- **Why:** the strongest step. Under 6.3.b, confirming the cryptographic features gives validity score 3; looking at visible features gives 2.
- **What it needs:** a small phone app, because a web page can't read the chip. NFCPassportReader (iOS, MIT) and JMRTD (Android and Java, LGPL) are candidates; licences as reported to us, to be checked before use.
- **What must be verified:** the signature on the data against the issuing country's certificate, and that the chip isn't a copy. Data that was only read must never count as authentic (AT-18).
- **Open:** where the countries' certificates come from and on what terms. Not confirmed.
- **Gate:** M10.
- **Driving licences:** the EU's [description of the current UK card](https://road-safety.transport.ec.europa.eu/road-safety-member-states/driving-licence-member-states/driving-licence-models/united-kingdom-uk7_en) lists its security features and mentions no chip (read). DVLA has not confirmed it to us.

## (b) Comparing two faces by machine

- Amazon Rekognition's [Face Liveness](https://docs.aws.amazon.com/rekognition/latest/dg/face-liveness-faq.html) isn't offered in London; the nearest region is Ireland. Face comparison is reported to be offered in London (not confirmed).
- Ready-made models differ in their licences: InsightFace's are reported to be for non-commercial research only, and OpenCV's SFace to be Apache 2.0 (both not confirmed).
- Either way this creates **biometric data** to identify a person. It needs the DPIA, a legal basis and an alternative first, and measured error rates for different groups of people (15_testing). Not before then.
- A score would be one more help for the reviewer, never a decision.

## (c) What we don't build or claim

Detection of forged documents, and certified liveness. Both need large lawful data sets and independent testing (M13). If they are needed, they come from a contracted supplier; the adapter skeleton stays ready, not connected.

## Order, if it goes on

1. Reviewer training and official templates: no code, the biggest gain.
2. The chip, when a phone app is worth it.
3. Face comparison, only after the DPIA.
