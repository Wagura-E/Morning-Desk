# The Morning Desk: your own web app, with Claude first and a backup script

This folder is the complete Morning Desk: a website that keeps every daily edition in an archive, and a backup script that builds the edition itself whenever Claude can't.

## How it works each morning

| Time (Nairobi) | What happens |
|---|---|
| 9:34 | Claude researches and writes the edition (news, essay, quote, markets, NBA, three stories) and saves it into this repository. |
| 10:45 | A GitHub Action checks whether today's edition exists. If it does, it does nothing. If not (Claude unavailable, or the run failed), it builds one from public news feeds and the story catalogue. |
| 13:15 | A second check, in case the first one was skipped. |

The page footer says which one built each edition ("Written by Claude" or "Built by the backup script").

```
docs/index.html                  the website (one page)
docs/data/toc.json               list of editions, newest first
docs/data/editions/              one JSON file per day
catalogue/african_fiction.json   the African story catalogue (see below)
build_edition.py                 the backup script
import_archive.py                imports the archive from the claude.ai version
sources.json                     the feeds the backup script reads
quotes.json                      anchor quotes for backup days
state/used.json                  what has already been shown, so nothing repeats
claude_task/                     Claude's morning instructions (now, and for the GitHub setup)
.github/workflows/               the backup schedule (free on GitHub)
```

---

## Setting it up

### 1. Put it on GitHub (free)

1. Create a free account at github.com if you don't have one.
2. Create a new repository, for example `morning-desk`, and upload everything in this folder, including the hidden `.github` folder. On the command line: `git init`, `git add .`, `git commit -m "Morning Desk"`, then push.
3. **Settings > Pages**: under "Build and deployment" choose **Deploy from a branch**, branch **main**, folder **/docs**, then Save. After a minute GitHub shows your link, e.g. `https://YOURNAME.github.io/morning-desk/`. That link is your web app.
4. **Settings > Actions > General**: under "Workflow permissions" choose **Read and write permissions**, then Save.
5. **Actions** tab > **The Morning Desk (backup)** > **Run workflow**, and tick "force" once, to check that the backup works.

GitHub Pages sites on free accounts are public to anyone who has the link. A news digest has nothing private in it. If you want it hidden, Cloudflare Pages with Cloudflare Access is a free alternative.

### 2. Let Claude write into it

Connect your GitHub account to Claude and give it access to this repository, then tell Claude the repository name. Claude will switch the morning task to the version in `claude_task/after_github.md`, which saves each edition straight into the repository.

Until then, the morning task keeps writing into the Morning Desk page on claude.ai (`claude_task/now_artifact.md`).

### 3. Bring the archive over

On the claude.ai Morning Desk, press **Copy whole archive (JSON)** at the bottom of the page, paste it into a file named `archive.json` in this folder, and run:

```
python import_archive.py archive.json
```

Then commit and push. Every edition so far appears on the GitHub site.

### Trying it on your own computer

You need Python 3.10 or newer.

```
pip install -r requirements.txt
python build_edition.py --check-feeds     # tests every feed; prune any marked BAD
python build_edition.py --dry-run         # builds an edition and prints it without saving
python -m http.server -d docs 8000        # then open http://localhost:8000
```

---

## The African story catalogue

Every edition carries three free-to-read pieces by African writers, shown right after the essay:

- **From the archive**: a work first published before 2000. These go as far back as the written record does: ancient Egyptian tales (*The Shipwrecked Sailor*, around 1900 BC), Terence and Apuleius of Roman North Africa, Perpetua's prison diary (Carthage, AD 203), Augustine, Ethiopia's *Kebra Nagast*, Equiano and Cugoano, Olive Schreiner and Sol Plaatje, Naguib Mahfouz, Mongo Beti and Baalu Girma.
- **Recent**: new fiction, either a new post from an African magazine or a recent story from the catalogue: prize winners, translated fiction from Arabic, French, Portuguese, Wolof and Malagasy, and new writers.
- **True story**: creative nonfiction (memoir, personal essay, narrative reportage), or a new post from a storytelling blog such as Bikozulu or Magunga. Older true stories count too: Gronniosaw (Bornu, 1772), Venture Smith (1798), Omar ibn Said (Futa Toro, written in Arabic in 1831).

Rules: never more than one true story a day, so fiction is always at least two of the three. The three pieces are by different writers and, where possible, from different regions, rotating through North, West, Central, East and Southern Africa and the islands. No piece repeats within 120 days, and no writer within 14 days.

The catalogue has 137 entries from 34 countries. **68 are verified** (10 of them true stories): the page was opened and the full text confirmed as free to read and legitimately published (public domain, or published free by the magazine, prize, newspaper or author). 67 are **candidates**: they come from reliable listings and are checked before they are ever shown. 2 were checked and **rejected** (one paywalled, one withdrawn from a prize), so they are never re-checked.

The catalogue file also holds a **sources** list: African newspapers that publish fiction, prizes whose winners are free online (Caine, Commonwealth, Short Story Day Africa, Nommo, Afritondo, the UN Economic Commission for Africa anthologies), magazines and journals, speculative-fiction venues, translation sites for Francophone, Lusophone and Arabic writing, storytelling blogs and newsletters in the Bikozulu mould (Magunga, Nairobi Profiles, Kizungu Mingi, Sooo Many Stories, Flash Fiction Ghana, Zikoko's true-story series), and public-domain archives. At least three days a week, one of the stories comes from a blogger. Claude works through it every morning. One gap to know about: the Daily Nation's old Friday short-story column can't be used, because nation.africa is behind a subscription and blocks automated reading.

**It has to keep growing.** Three pieces a day use about 21 stories a week. Claude's morning task checks and adds at least four stories a day, giving priority to works from before 2000 (the scarcest, because most older African fiction is still under copyright and not legally free online) and to countries that are under-represented: Central Africa, West Africa beyond Nigeria, the Horn and the islands. If the backup script ever runs out of unused stories, it shows the one shown longest ago rather than leaving the section empty.

To add a story yourself, copy an entry in `catalogue/african_fiction.json`, fill in every field, and set `"status": "verified"` only after confirming the full text is free to read.

---

## What the backup script can and can't do

| Part | Claude | Backup script |
|---|---|---|
| News sections | Reads the coverage and writes a 1 to 2 sentence takeaway | The publisher's own summary from the feed (or an AI rewrite, see below) |
| Essay | An original 800 to 1,000 word piece on the weekday rotation | A free long read from theology, philosophy or ideas publications, on the same rotation |
| Stories | Picks from the catalogue, checks new pieces and grows the catalogue | Picks from the verified catalogue and new magazine and blog feed posts; cannot verify new pieces. True stories are fewer, so on long backup runs they repeat sooner (about every 10 days) |
| Banner | A hand-picked curiosity | The newest unused item from offbeat feeds, or Wikipedia's featured article |
| Quote | Chosen to fit the day | The next quote in `quotes.json` |
| Markets | Searched each morning, including the NSE when available | USD/KES, Brent, gold, S&P 500, US 10-year and Bitcoin from free sources (no free NSE feed) |
| On this day | Chosen by Claude | An event from Wikipedia's "On this day" |
| NBA | Researched recaps | Final scores, overtime and blowout tags and top scorers from ESPN's public scoreboard |

Feeds change or disappear over time. Run `python build_edition.py --check-feeds` every month or so and fix anything marked BAD in `sources.json`.

### Optional: another AI for backup days

If you have access to an AI service with an OpenAI-compatible API (OpenAI, Google Gemini, Groq, OpenRouter, or a free local model through Ollama), the backup script can use it to rewrite summaries and write the essay. On GitHub, add `LLM_BASE_URL`, `LLM_API_KEY` and `LLM_MODEL` under **Settings > Secrets and variables > Actions > Secrets**, and `LLM_WRITE_ESSAY` = `1` under **Variables** for essays. If the AI fails, the script falls back to feed summaries and linked long reads.

### Changing things

- **Sources:** edit `sources.json`. Google News search feeds work for almost any topic; change the words after `q=`.
- **Backup timing:** edit the `cron` lines in `.github/workflows/morning-desk.yml` (UTC, which is Nairobi time minus 3 hours).
- **Essay rotation:** edit `ROTATION` near the top of `build_edition.py`, and the matching lines in `claude_task/`.
