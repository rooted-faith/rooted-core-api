---
status: accepted
---

# Atomic daily devotion completion and encounter recording

Separate writes can save a response without recording its Encounter day or credit an encounter without answers. Commit the private response, Encounter day, and streak update in one transaction after validating every required answer. Retrying the same completion must preserve subsequent edits and count the date once. A separate same-day edit changes only the selected answer or optional note.

## Local date boundary

This narrows the date restriction in [ADR 0013](0013-verify-write-local-date-from-timezone-header.md) and [ADR 0018](0018-diary-and-daily-devotion-response-boundary.md) for first completion only. A signed-in reader who began before midnight may finish the previous lesson until 00:30 in the starting time zone. Redis holds server evidence of the start, without private text. Same-day completion remains available when Redis is unavailable. Late completion credits the original date and must preserve any newer encounter and its effect on the streak.

## Transition

Keep the two existing write APIs available until clients have switched and the new flow has been verified, then retire both. The atomic guarantee applies to the new completion operation during this transition.
