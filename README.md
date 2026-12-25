# Korosuke — local desktop agent

Say or type what you want; Korosuke figures out what you mean and does it on your Mac.
Runs fully local on free models via [Ollama](https://ollama.com). Named after Korosuke from the cartoon; rename any time with `KOROSUKE_AGENT_NAME`.

## What v1 does
- **Understands paraphrases** with hybrid search: BM25 (exact words) + embeddings (meaning).
  "reply to this email" = "I want to reply this email" = "give the person a reply" = "shoot them a response".
- **Opens apps and sites**: "launch outlook", "take me to gmail", "I wanna use spotify" (typos tolerated).
- **Calculates**: "what's 18 percent of 75", "square root of 144". Math is computed in Python, never by the LLM.
- **Wake word**: "hey Korosuke", "Korosuke, …", plus common Whisper slips ("Corsook", "Courseuke", "koro suke") all wake it.
- **Voice (step 2)**: tap right ⌥ Option to start, tap again (or just stop talking) to send. Local Whisper transcribes, Korosuke acts and answers out loud.
  Number words and Whisper slips handled ("twenty five times for" → 25 × 4).
- **Writes emails (step 3)**: "email my professor that I need an extension" → Korosuke drafts it in Outlook,
  reads it back, and asks "Should I send it?". It sends **only** after you say "send" / "yes, send it".
  "no", "cancel", "wait" or silence for 5 minutes = not sent; the draft stays in Drafts.
- **Unread mail summary (step 4)** across all your Gmail accounts: one line per email, ↩︎ needs-reply and ⚠️ urgent flags.
- **Screen context (step 5)**: "reply to this email", "give the person a reply saying 4pm works", "what's on my screen".
- **Multi-step (step 6)**: "open notes and then what is 12 times 12"; pauses for your "send"/"yes", then continues.
- **Menu bar app (step 7)**: 🐱 idle · 🎙 listening · 💭 thinking · ❓ waiting for you. Type commands with ⌘K.
- **Calendar, routines, memory (step 8)**: "what's on tomorrow", "every weekday at 8 brief me on mail and meetings",
  "remember my professor's email is lee@school.edu", "remember I prefer short emails", "what do you remember".

## Setup
```bash
brew install ollama && ollama serve        # if not running
ollama pull qwen2.5:7b && ollama pull nomic-embed-text
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env                       # optional
```
**macOS permissions for voice** (System Settings → Privacy & Security), granted to the app you run Korosuke from
(Terminal, iTerm, VS Code…):
- **Microphone**: to record.
- **Input Monitoring** (and Accessibility if asked): so the push-to-talk key works while other apps are in front.
First voice run downloads the Whisper model (~150 MB for `base.en`) to `~/.cache/huggingface`.

## Use
```bash
source .venv/bin/activate
python -m korosuke --voice                      # push-to-talk: hold right Option, speak, release
python -m korosuke --audio note.m4a             # run a recorded voice command
python -m korosuke                              # typed, interactive
python -m korosuke "open calculator"
python -m korosuke --dry-run --explain "give the person a reply"   # show scores, don't act
python -m korosuke --wake "hey korosuke what is 25 times 4"            # simulate voice wake
python -m pytest -q
```
### Email
| You say | Korosuke |
|---|---|
| "send an email to priya saying I'll be 10 minutes late" | Drafts it, shows/speaks it, asks to send |
| "yes, send it" / "send" / "go ahead" | Sends that draft |
| "no" / "cancel" / "don't send it" / "wait" | Doesn't send; draft stays open |
| anything else | Runs as a new command; the draft keeps waiting |

- **Where drafts go**: desktop Outlook (AppleScript) when installed; otherwise Outlook on the web opens a
  prefilled compose page and *you* press Send (a browser page can't be sent by script). Set `KOROSUKE_EMAIL_APP`
  to `mail` for Apple Mail or `gmail_web` for Gmail.
- **New Outlook for Mac has almost no AppleScript support.** Use *Legacy Outlook* (Outlook → Help → Revert to
  Legacy Outlook) for desktop drafting and voice-send; otherwise Korosuke falls back to the web automatically.
- **Who is "my professor"?** Names resolve from `~/.korosuke/contacts.json` (copy `contacts.example.json`), then
  Contacts.app. Not found or several matches → the draft opens without that recipient and voice-send is disabled.
- **Drafts are checked**: wrong language or dates/numbers you never said trigger one automatic rewrite, then a
  "Check the draft" warning if still there.

### Always listening + family names
- Just say **"Korosuke, open notes"** — no key, no window needed (window/Dock are optional). "Korosuke" alone → it says
  "Yes?" and the next sentence is the command. Questions ("Should I send it?") can be answered without the name.
  Anything said *without* the name is ignored. Korosuke doesn't listen while it is talking. Pause/Resume in the menu
  or window. Audio is transcribed locally and never stored (only the last utterance, for debugging).
- **"send message to mother / baba / didi saying …"** works without teaching: family words are matched to how people
  save contacts (mother → Mom, Mummy, Aai, Maa…; father → Dad, Papa, Baba…; sister → Didi, Tai, Akka…) — exact names only.
  Not in Contacts? Korosuke opens the chat via **WhatsApp's own search** and asks you to check the chat name before "send".
  Two matches (e.g. "Mom" and "Aai") → it asks which: "remember mother means Aai".

### Korosuke.app (open it like WhatsApp)
```bash
packaging/build_app.sh --install      # builds dist/Korosuke.app and copies it to /Applications
```
Then open **Korosuke** from Launchpad / Spotlight / Applications (drag it to the Dock if you like). It lives in the
menu bar (🐱), no Dock icon. First launch shows a welcome → **Set up** walks through every permission for *Korosuke*
(not Terminal). Menu: **Start at login**, **Set up permissions…**, Dry run, Speak replies, Quit. Logs: `~/.korosuke/logs/app.log`.
- `--install` copies the code + environment to `~/Library/Application Support/Korosuke/runtime` and the app runs that
  copy (macOS blocks apps from reading Desktop/Documents). After you change code, run `packaging/build_app.sh --update`
  (copies code + restarts, keeps permissions). Start Korosuke from the Dock/Spotlight: if another app (e.g. an IDE
  or AI assistant's terminal) launches it, macOS applies *that* app's permissions instead of Korosuke's. Use `--install` only when the launcher/icon changes — it re-signs the
  app, and macOS may then need Accessibility switched off/on again for Korosuke.
- Only one Korosuke runs at a time; quit a Terminal-started one before opening the app.

### First-time setup checklist (≈10 min, once)
Run these in the macOS **Terminal** app (not the Claude app's terminal — permissions go to the app Korosuke runs in):
1. `python -m korosuke --setup` → click **Allow/OK** on each prompt; flip the switch when Settings opens:
   Microphone · Accessibility · Input Monitoring · Screen Recording · Contacts · Calendars · Automation (System Events,
   Contacts, Mail). Then quit Terminal (⌘Q) and reopen. Check: `python -m korosuke --permissions`.
2. System Settings → **Internet Accounts** → add Google / Outlook / school → tick **Mail** and **Calendars**.
3. `.env` (copy `.env.example`): `KOROSUKE_DEFAULT_COUNTRY_CODE=1` (or 91), optional `KOROSUKE_USER_NAME=Your Name`.
4. Teach people & preferences by voice or typing: "remember mom's number is +…", "remember dad means <contact name>",
   "remember editor means Kiro", "remember my name is …", "remember I prefer short emails".
5. First `--voice` / `--menubar` run downloads the Whisper speech model (~150 MB). Keep Ollama running (`ollama serve`).

### What needs connecting? (almost nothing)
| Feature | Setup |
|---|---|
| Apps, Dock, Finder search, WhatsApp, clipboard, calculator, web search, ask Claude/ChatGPT | **None.** Uses what's on your Mac. |
| Unread mail | **Easiest:** System Settings → Internet Accounts → add Google/Outlook/school → tick Mail. Korosuke reads unread mail from Mail.app. (Gmail API in "Gmail" below is optional.) |
| Calendar | Same Internet Accounts → tick Calendars |
| macOS permissions (one-time "Allow" clicks, only you can grant) | Microphone, Accessibility (+ Input Monitoring), Screen Recording, Contacts, Calendars, Automation |

### Web & Finder search
| You say | Korosuke |
|---|---|
| "search for best laptops 2026", "google weather in boston", "look up campus library hours" | Google in your browser |
| "search youtube for lofi music" | YouTube results |
| "ask claude how do black holes work", "search on claude what is RAG" | claude.ai with the question typed in |
| "ask chatgpt …", "search perplexity …", "find … on amazon / maps / github / wikipedia" | That site |
| "open claude" | The Claude desktop app |
| "find my resume pdf", "where is my project report", "find photos from goa" | Spotlight search, newest first, #1 shown in Finder |

### Dock, clipboard, WhatsApp
| You say | Korosuke |
|---|---|
| "open kiro" / "open whatsapp" / "open finder" | Opens it. Knows every app in your Dock (even ones outside /Applications). |
| "open all apps in my dock" / "…in the lower bar" | Lists them, asks "yes?", then opens all |
| "open vs code and write this python code from the clipboard" | Saves the clipboard as `snippet-….py` in `~/Documents/Korosuke/snippets` and opens it in VS Code |
| "write the code I copied" | Same, in the last app you opened, or your `editor` (see memory) |
| "paste the clipboard into notes" | Activates Notes and pastes (⌘V) — needs Accessibility permission |
| `open whatsapp write mom "on my way"` / "whatsapp dad saying dinner is ready" | Opens the chat with the text typed in, asks "send?", presses Return only after "send" |

**Teach names once (memory):**
```
remember mom's number is +1 480 555 0100      # WhatsApp number (saved in ~/.korosuke/phones.json)
remember dad means Papa Sharma             # "dad" = that contact in Contacts.app (number looked up there)
remember editor means Kiro                    # "write the code I copied" opens Kiro
remember browser means Google Chrome          # aliases work for any app name
```
"forget mom's number" removes it. Unknown person → Korosuke tells you exactly what to say to teach it.

### Gmail (step 4) — one-time setup
1. https://console.cloud.google.com → new project → enable **Gmail API** and **Google Calendar API**.
2. OAuth consent screen → External → add yourself as a test user.
3. Credentials → Create OAuth client → **Desktop app** → download JSON → save as `~/.korosuke/google/credentials.json`.
4. For each account: `python -m korosuke --add-google-account personal` (then `school`, …). Browser sign-in, read-only access.
Then: "summarize my unread emails". Email text is summarised by the local model only; nothing leaves your Mac.

### Screen (step 5)
- Mail.app / Legacy Outlook in front → reads the **selected email** directly (exact text).
- Anything else (Gmail in Chrome, PDFs…) → screenshot of the front window + Apple Vision OCR (local, no model download).
  Needs **Screen Recording** permission for the app you run Korosuke from.
- "reply to this email" without saying what → Korosuke asks "What should I say?". Same confirm-before-send as step 3.
- The sender's address is only used if it's literally visible on screen; otherwise you fill it in.

### Multi-step + history (step 6)
Split on "then", "and then", "after that", ";" — and "and" only when followed by an action verb ("email Bob and Alice"
stays one step). Nothing after "saying"/"that" is ever split, so dictated text can't trigger actions.
Opened apps are verified running (one retry). `python -m korosuke --history 20` shows the action log.

### Menu bar (step 7)
```bash
python -m korosuke --menubar
```
Tap right ⌥ to start talking, tap again or pause to send — or click **▶︎ Start listening** in the menu (⌘L). Menu: what it heard, last result, recent actions, "Type a command…" (⌘K), Dry run, Speak
replies, logs. If the first row says **Hotkey blocked**, click it and enable Accessibility for your terminal app.

### Calendar, routines, memory (step 8)
- **Calendar**: every account in macOS Calendar.app (asks Calendar permission once) + Google Calendar accounts from step 4.
  Duplicates across calendars are merged.
- **Routines**: "every morning at 8 summarize unread mail and today's meetings" → Korosuke asks first, then installs a
  launchd job (`~/Library/LaunchAgents/com.korosuke.routine.*.plist`). At that time: notification + spoken brief +
  saved to `~/.korosuke/briefs/`. Manage: `python -m korosuke --routines`, `--remove-routine morning-brief`,
  `--run-routine morning-brief`. "brief me" runs it right now.
- **Memory** (`~/.korosuke/memory.json`): contacts go to `contacts.json` (so "email my professor" works), your name signs
  emails, preferences ("I prefer short emails") are added to every draft. "what do you remember", "forget …" use the
  same hybrid search.

Teach new phrasings: add examples to `korosuke/intents.py`. No code change needed.

Logs (tokens, latency per model call): `~/.korosuke/logs/calls.jsonl`. Cache: `~/.korosuke/cache.sqlite`.

## How it decides
1. Hybrid match against intent examples → `score = 0.6·semantic + 0.4·lexical`.
   Accept if `score ≥ 0.55` and it beats the runner-up by `≥ 0.05`.
2. Otherwise the LLM picks an intent from the catalog (JSON-schema constrained, `null` allowed → "unknown").
3. Arguments: deterministic parser first (app name, math), LLM extraction only as fallback; results validated with Pydantic.

## Roadmap
1. ✅ Text → intent → open apps / calculate
2. ✅ Voice in (faster-whisper) + voice out (`say`), push-to-talk hotkey
3. ✅ Compose email in Outlook (AppleScript) — always confirm before sending
4. ✅ Gmail (API, multiple accounts): summarise unread
5. ✅ Screen context: "reply to this" uses what's on screen (selected email or OCR)
6. ✅ Multi-step planner with verify/retry, action log
7. ✅ Menu bar app
8. ✅ Calendar, routines (morning brief), memory

## Contributing

Open source under the MIT license (see `LICENSE`). Only the maintainer pushes to `main`; everyone else forks the repo and opens a pull request. See `CONTRIBUTING.md`.

## DECISIONS
| Decision | Why | Alternative rejected |
|---|---|---|
| Ollama local (qwen2.5:7b, nomic-embed-text) | Free, offline, private; already installed | Gemini/Groq free tiers: data leaves laptop, rate limits |
| Hybrid BM25 + embeddings for intents | BM25 nails exact words ("unread", "reply"), embeddings catch paraphrases ("shoot them a response") | Pure LLM classification: slow (~1s+), nondeterministic; pure embeddings: misses keyword cues |
| Weighted fusion with coverage-scaled BM25 | Gives calibrated [0,1] score usable as a confidence threshold | Reciprocal rank fusion: rank-only, no absolute confidence to decide "unsure" |
| LLM only as fallback | Most commands resolve in ms with no LLM call | LLM-first routing |
| Math via regex + safe AST eval | Exact, safe, testable | Letting the LLM do arithmetic (wrong answers) / `eval` (unsafe) |
| Fuzzy + phonetic wake word on transcript | STT misspells names; cheap, tunable via `KOROSUKE_WAKE_ALIASES` | Exact match (brittle); dedicated wake engine (Porcupine needs key) — may revisit in step 2 |
| Planned intents in catalog now | Lets you test understanding before tools exist | Adding intents only when tools ship |
| Offline hashing embedder fallback | Agent + tests still run without Ollama | Hard failure |
| Push-to-talk (hold key) for voice | Zero false triggers, no always-on mic, instant; wake word becomes optional while key held | Always-listening wake word now: needs continuous VAD + more CPU; planned later |
| faster-whisper `base.en`, int8, CPU, VAD on | Free/offline, ~0.65 s per command on this Mac, good accuracy for short commands | Cloud STT (privacy, cost); `small.en` (slower; switch via `KOROSUKE_STT_MODEL`) |
| Whisper `initial_prompt` with agent + app names | Biases spelling toward "Korosuke", "Outlook", "Gmail" | Post-hoc spelling fixes only |
| Decode audio files with `afconvert` + `wave` | PyAV 19 breaks faster-whisper's decoder and no older wheels exist for Python 3.13 | Pinning old `av` (needs ffmpeg build from source) |
| Spoken numbers + homophones fixed deterministically ("times for" → ×4) | Whisper often writes "for/to"; rule only fires right after an operator, so "add 5 to 10" stays correct | Asking the LLM to repair transcripts (slow, unpredictable) |
| Lone number is not a calculation | "25 = 25" hid a mis-heard command; now falls back to LLM / asks again | Accepting any number |
| macOS `say` for TTS, interrupted on next key press | Built-in, free, no latency; talking over Korosuke stops it | Neural TTS models (download, slower) — possible upgrade |
| Never send without an explicit "send" reply | Sending is irreversible; the draft is visible first and the reply is matched by fixed rules | Auto-send, or letting the LLM judge "yes" (could misfire) |
| Confirmation = whole-utterance match, negation wins, 5-min expiry | "send an email to bob" must not count as "send"; "no, send it" is unclear so it's a no; a late "send" must not act | Keyword search for "send"/"yes" anywhere |
| Recipients extracted by regex, LLM only writes subject/body | qwen2.5:7b often left recipients empty; regex is exact and testable | Trusting the model for who to email |
| Fact/language guard + one retry on drafts | 7B model sometimes switched to Chinese or added "next week"; checks are deterministic | Shipping raw model output / bigger model (slower) |
| Draft opens visibly; Outlook failure → Outlook web | You can always see and edit before anything goes out; works on Macs without desktop Outlook | Hidden drafts; hard error when Outlook missing |
| Message ids validated as digits before building send scripts | Prevents AppleScript injection via handles | String-concatenating unchecked ids |
| Gmail API (read-only scope), one token per account | Official, multi-account, no passwords stored; tokens in `~/.korosuke/google` (chmod 600) | IMAP + app passwords (secrets in files); scraping Gmail web |
| Summaries from metadata + snippet, local LLM | Fast, few tokens, email content never leaves the Mac | Full bodies (slow on 7B) / cloud model |
| "?" in an email ⇒ needs reply (rule) | Model often left the flag null | Trusting the model alone |
| Screen: selected-message AppleScript first, else Apple Vision OCR | Exact text when possible; OCR is local, accurate, no multi-GB vision model | llama3.2-vision (8 GB download, slower, hallucinates addresses) |
| Sender address only if literally on screen | Prevents emailing a guessed address | Trusting extracted address |
| Keyword rules before hybrid scoring (reply/remember/forget/every-morning) | A few words are unambiguous; rules are exact and testable | Letting the 7B model choose (it routed "give the person a reply…" to compose) |
| Reply body field required (not nullable) | qwen returned null when allowed | Nullable field + retry loop |
| Deterministic step splitting, content after "saying/that" never split | Predictable; dictated text can't become commands ("…and send it") | LLM planner (slow, can invent steps) |
| Plans pause on confirmations and resume after | "email X; open Y" must not run Y's side effects before you decide on X | Abort whole plan / skip the question |
| Verify app opens via running-apps list, retry once | `open` can return 0 while launch fails | Trust exit code |
| rumps menu bar, UI reads state on a main-thread timer | PyObjC UI isn't thread-safe; voice runs on background threads | Updating menu from voice thread; Electron/Tauri overlay (heavy) |
| Hotkey permission checked and shown | Without Accessibility the key silently does nothing | Silent failure |
| EventKit + Google Calendar, merged and deduped | EventKit already covers iCloud/Exchange/Google synced to Calendar.app | Google-only |
| Routines via launchd LaunchAgents, created only after "yes" | Runs even if Korosuke isn't open, survives reboot; persistent system change needs consent | Always-running scheduler process; cron |
| Generic PendingConfirm for risky non-email actions | One confirm path for sends, routines, future actions | Per-feature confirmation code |
| Memory reuses hybrid index; contacts/name/preferences feed email | One retrieval system; memory immediately improves drafts | Separate vector DB |
| WhatsApp via `whatsapp://send?phone=&text=` + Return only after "send" | Official deep link opens the right chat with text typed but unsent; one keystroke after explicit consent | Clicking through WhatsApp's UI by coordinates (fragile); WhatsApp Business API (paid, not for personal chats) |
| People mapped by memory: number, or alias → Contacts.app | "mom" isn't a contact name; you teach it once, by voice | Guessing a contact by fuzzy name (could message the wrong person) |
| Several numbers for one person → refuse and ask | Never message a guessed number | Picking the first |
| Clipboard code → saved file opened in the editor | Reliable in VS Code/Kiro (no focus/keystroke races), file is kept | Typing/pasting into the editor window |
| Non-editor apps → ⌘V paste via System Events | Works in any app (Notes, Mail, chat apps) | Per-app scripting |
| Dock read from `com.apple.dock.plist` | Exact list in your order; includes apps outside /Applications | Guessing from running apps |
| "open <installed app>" decided by rule | Examples for WhatsApp/clipboard mention app names and stole plain "open whatsapp"/"open vs code" | Pure similarity scoring |
| "Open all Dock apps" asks first | 18 apps at once is disruptive | Opening immediately |
| Web search = open the search/AI page in your browser | Zero setup, no API keys, you see real results | Scraping results / paid search APIs |
| Ask Claude via `claude.ai/new?q=` | Opens Claude with your question already typed | Driving the desktop app with keystrokes |
| Finder search via Spotlight (`mdfind`) in your home folder | Instant, uses the index macOS already keeps | Walking the disk |
| Unread mail from Mail.app when Gmail API isn't set up | One sign-in in System Settings covers Gmail, Outlook, school accounts | Requiring Google Cloud OAuth |
| Thin native .app (Swift launcher → project venv) instead of py2app | Builds in seconds, uses the same tested code, no bundling of ctranslate2/pyobjc | py2app/PyInstaller (huge, fragile with native libs) |
| Launcher spawns Python as a child | macOS credits permissions to Korosuke.app, prompts say "Korosuke" | exec/shell-script bundle (permissions land on Python/Terminal) |
| LSUIElement + accessory activation policy | Menu bar app, no Dock icon, like other menu bar utilities | Regular app with Dock icon |
| Ad-hoc codesign with fixed identifier | Stable identity so permissions persist across rebuilds on this Mac | Unsigned (permissions reset), paid Developer ID (not needed locally) |
| Single-instance lock | Two copies would both react to the talk key | Allow duplicates |
| Talk key via native NSEvent monitors on the main thread | pynput's background thread calls a keyboard-layout API that current macOS kills the app for (SIGTRAP) | pynput |
| Launcher runs a real NSApplication loop | macOS sends "reopen" when you click the Dock icon again; a launcher without an event loop showed "not responding" | Blocking `waitUntilExit()` launcher |
| Continuous listening with wake word, transcribing only voiced segments | Hands-free; energy segmenter + local Whisper, no cloud, no wake-word licence | Dedicated wake engines (Porcupine needs a key); streaming everything to Whisper (CPU) |
| After a command the name is required again (unless Korosuke asked a question) | Nearby conversation must not trigger actions | Open follow-up window after every command |
| WhatsApp auto-send after a 3 s "say cancel" window, saved numbers only; Return pressed only if WhatsApp is frontmost | Hands-free sending you asked for, with a last chance to stop and no keystrokes into the wrong app | Always confirm (slower); blind keystrokes |
| Family-word expansion, exact matches only | "ma"/"di" prefixes would match Mark/Dinesh | Fuzzy contact matching |
| WhatsApp search fallback, still gated by "send" + "check the chat name" | Covers people only in WhatsApp, never sends without consent | Refusing unknown names |
| Tap to start / tap to stop (+ auto-stop after 1.5 s quiet) by default | No holding a key while talking; usually one tap is enough | Hold-to-talk only (still available: `KOROSUKE_TALK_MODE=hold`) |
| sqlite cache keyed by sha256 of input | Stdlib, persistent, repeat commands cost 0 tokens | In-memory cache (lost on restart) |
| Repo holds no personal data: tests and examples use fake names, `example.edu` / `school.edu` emails and `+91 90000 0000x` / `555` numbers; your contacts, phones, memory and Google tokens stay in `~/.korosuke` and `.env` (git ignored) | The project is public | Committing real contacts or test numbers from your phone book |
