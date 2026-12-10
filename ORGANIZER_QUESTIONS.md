# Clarification request — Night Watch (Mission 01)

Draft for the team to send to the organizers (BLUEPRINT 2.4). Copy the message below.

---

Hello, we have five short questions about Night Watch where the Problem Statement and Rule Language don't seem to settle the answer. A one-word answer for each would help.

1. **Several matching rules, final decision.** When two or more non-stop rules match (for example one HOLD and one APPROVE, or HOLD and DECLINE), is the final decision (a) the most severe (DECLINE > HOLD > APPROVE), or (b) the decision of the first matched rule in evaluation order?

2. **Several matching rules, reason_codes.** In that case, does `reason_codes` list (a) the reason of every matched rule in evaluation order (without duplicates and without NONE), or (b) only the reasons of the rules whose decision equals the final decision? And when no rule matches, is it `[default.reason]`?

3. **Gap timeout start.** Does the `gap_timeout_ms` clock for a missing seq start when a later seq first arrives (blocked behind the gap), or at some other moment?

4. **Duplicate "same payload".** For PAYLOAD_MISMATCH, should `received_at` be ignored when comparing a duplicate with the first copy (since it is delayed by different amounts)?

5. **FRAUD verdict on an unprocessed transfer.** If an ANALYST_VERDICT FRAUD names a `ref_seq` that was never processed (lost, given up, or still in the future), should the payee still become `counterparty.confirmed_fraud`? (We assume no, because the payee is only known from a processed transfer.)

Also: the Problem Statement refers to the **"Night Watch Participant Guidelines"**, but it was not in the ZIP. Could you share it, or the submission form link?

Thank you!

---

## What we do until they answer
| Q | Current behaviour | Where to flip |
|---|---|---|
| 1 | (a) most severe | `contracts.DECISION_POLICY` (read by Dev 2's evaluator) |
| 2 | (a) all matched, dedup, no NONE; `[default.reason]` if none | `contracts.REASON_POLICY` (Dev 2) |
| 3 | starts when a later seq is blocked by the gap | `app/sequencer.py` `_arm_timer` |
| 4 | `received_at` ignored | `app/validation.py` `canonical` |
| 5 | no | `app/pipeline.py` `_verdict` |
