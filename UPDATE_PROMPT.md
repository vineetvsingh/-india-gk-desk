# Daily update prompt

Paste this into Claude Code from this folder (or run `claude -p "$(cat UPDATE_PROMPT.md)"`):

---

Update the India GK Desk for today (IST).

0. Run `git pull` first: GitHub adds new headlines to `data/feed.json` every hour. Do not edit that file. Its recent headlines are a good list of leads for step 1.

1. Web-search today's and yesterday's Indian news relevant to competitive exams (UPSC, SSC, banking, state PSC): appointments, government schemes, bills/laws, RBI/economy data, reports & indices, defence, science & space, international relations, awards, sports, important days.
2. Pick 5–8 stories not already in `data/news.json`. For each add an item: `date` (event date), `cat`, `head`, `sum` (2–3 sentences, own words), `facts` (2–3 exam points), `src`, `url`, and where possible a quiz question `q`, answer `a`, and 3 plausible wrong options `w`.
3. If any story changes who holds a post in `data/people.json`, update that row (`name`, `since`, `note`, `new: true`), add a line to `changes`, and set `checked` to today. In `upcoming`, remove dates that have passed and add any newly fixed future date (a retirement, a term end, the next MPC meeting).
4. Set `updated` in `data/news.json` to today. Drop news items older than 60 days. If a figure in `glance` has a newer official release (repo rate, CPI, GDP, forex reserves and so on), update its value, date note and source.
5. Validate both JSON files, commit the two data files as the repository owner (no co-author or AI attribution lines), push to `main` so the live site updates, and tell me in 3–5 lines what was added or changed.
