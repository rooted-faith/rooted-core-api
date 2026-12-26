---
status: accepted
---

# Normalize reflection questions, translations, and answers

Parallel arrays tie answers to prompt positions, so a reorder or a difference between translations can associate a private answer with the wrong question. Give each Reflection question a stable identity within its Devotion, a separate display position, one translation per active locale at publication, and at most one answer per daily response. A Devotion has one to three questions, with two by default.

This refines [ADR 0011](0011-devotion-pool-schedule-and-per-locale-translations.md). The additional joins let readers change languages and edit a single answer by question ID while each scheduled date retains its own response. Protect Scripture and questions for past lessons and the seven calendar days starting today. To revise protected content, duplicate the Devotion as an unscheduled draft with new question IDs.
