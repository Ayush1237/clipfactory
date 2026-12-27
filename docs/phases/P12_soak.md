# P12 — Soak test and go live

1. **48h DRY_RUN on the server** with real discovery + real rendering (publishing writes to data/outbox).
   Check: no crashes, inventory ≥ 1 day ahead, renders look right (open 10 previews), no duplicates in the plan.
2. Fix issues. Each fix gets a PROGRESS.md note.
3. **Go live with approval mode ON for 3 days**: you tap ✅/❌ on Telegram. This calibrates quality and catches rights mistakes.
4. Turn approval off. Watch the morning reports for a week.
5. After 7 days, P09 has enough data: review the first weekly insight, adjust profiles (keywords, creators, hooks).

## Go-live checklist
- [ ] YouTube quota increase requested/approved (or daily YT target lowered to the quota)
- [ ] YouTube API audit passed (uploads are public)
- [ ] Both IG accounts posting via API, tokens > 30 days left
- [ ] Every allowed creator has a rights_basis + proof note
- [ ] Morning report arrives at 08:00 IST
- [ ] Backup exists in R2
