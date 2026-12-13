# PrimeLedger — Prime sets for Warframe

*[Русская версия](README.ru.md)*

A small Windows app that turns screenshots of your Prime parts into a list of the sets you can
sell, with live prices from warframe.market. It reads the Prime parts itself, on your computer:
no AI account is needed for that.

![PrimeLedger: complete Prime sets with prices, vault status and the 90-day trend](docs/screenshot-sets.png)

- **Complete sets** — price on warframe.market, whether the set is vaulted, the 90-day price trend,
  and a warning when you have not mastered the item yet.
- **Almost complete** — which parts are missing and, right in the list, what they cost, what the
  finished set sells for and what the purchase brings. Open a set to see who sells the parts: the
  three cheapest sellers of each who are in the game right now, with a ready message for every one.
  Bought the part? One button puts it into your inventory.
- **Goals** — write down "I want four complete sets of this": the app counts from your inventory
  what to buy for that many, what it costs and what the sets will sell for, and keeps the goal at
  the top of the list until it is reached.
- **Ducats** — which sets give the most ducats per platinum, and a purchase calculator that picks
  the cheapest sets from sellers who are in the game right now and writes the message for each of them.
  And the other way round, "What to trade in to Baro": which of your spare parts are better
  traded in for ducats and which are better sold.
- **Selling help** — "as a set or as parts?", a ready listing for the trade chat, buyers who are
  in the game right now, and a platinum goal: what to sell to get the amount you need.
- **"Sold"** — one button takes the parts of a sold set out of the inventory and writes the deal
  into a journal, so the list stays right between two rounds of screenshots.
- **Collection** — every Prime set at once: what is mastered, what is complete, what is started.
- **Riven mods** — your Riven Mods read from a screenshot, each with the bottom of the market: what
  the cheapest Riven Mod for the same weapon is offered for on warframe.market, in all and among
  sellers who are online right now.
- **Relics** — your Void Relics read from screenshots and ranked by what refining them to Radiant
  adds to one opening: the ten most worth their Void Traces come first.
- **History** — what changed after every update of your inventory, what your sets are worth over
  time, and what you have earned from sales.
- **Screenshots with hints** — while you scroll the inventory and press F6, the app picks the
  screenshots up by itself and tells you with a sound when a row was skipped.

You can look at the app before adding your own inventory: on the first start it offers a made-up example.

Interface languages: English, Русский, Deutsch, Français, Polski, 简体中文.

![PrimeLedger: which sets give the most ducats per platinum](docs/screenshot-ducats.png)

The app never connects to the game. It works with pictures you took yourself and with public
data (the warframe.market API and the official Digital Extremes drop tables).

## Download and run

1. Take `PrimeLedger.exe` from the [Releases page](https://github.com/nazdrec/PrimeLedger/releases) and start it. Nothing needs to be installed;
   the window opens in Microsoft Edge or Chrome app mode (one of them must be present, as it is
   on Windows 10/11).
2. The exe is not code-signed, so Windows SmartScreen may show "Windows protected your PC" on the
   first start: choose *More info → Run anyway*. Some antivirus programs are suspicious of any
   packed Python program; you can build the exe yourself from this source (see below).
3. On the first start the app downloads the list of Prime sets from warframe.market (about a minute and a half).

Your data (inventory, settings, cache) lives in `%LOCALAPPDATA%\PrimeLedger`. To keep it next to the
exe instead (a portable copy), create a folder named `data` beside `PrimeLedger.exe` before the first start.

## Who reads your screenshots

**Prime parts — the app itself.** The list of Prime parts (*Inventory → Sell*) is read by plain
code and a text recogniser on the same computer: no account, no AI connection, and the
screenshots do not leave your computer. What it is not sure about — a caption or a number in the
corner — it does not guess: the tile goes to the review step together with its picture, and you
confirm it or put it right. The Russian game client is read by the line recogniser of
[PaddleOCR](https://github.com/PaddlePaddle/PaddleOCR) (the PP-OCRv5 model, fine-tuned on the game's captions;
Apache 2.0 license),
built into the exe together with [ONNX Runtime](https://github.com/microsoft/onnxruntime); where it
has doubts, Windows text recognition gives a second opinion. Other game languages need Windows
text recognition for that language (a Windows in that language has it; otherwise add the language
in *Windows Settings → Time & language → Language & region*). It does not read the Chinese client.

**Riven Mods, Relics and the Foundry screen — an AI model.** You choose how to reach it:
**Settings** (the sliders button at the top) → *AI connection*. Every person connects **their own**
account — nothing is shared and nothing is built into the app. The same connection can read the
Prime parts too, if you prefer: *Settings → Reading Prime parts*.

![PrimeLedger settings: language, who reads the Prime parts and the AI connection](docs/screenshot-settings.png)

| Connection | What you need | Cost |
|---|---|---|
| **Claude Code** (subscription) | [Claude Code](https://claude.com/claude-code) installed and signed in with your Claude account | uses the limits of your subscription |
| **Codex** (subscription) | the Codex app or CLI installed and signed in with your ChatGPT account | uses the limits of your subscription |
| **Claude API** | an Anthropic API key | pay per request |
| **OpenAI API** | an OpenAI API key | pay per request |
| **DeepSeek API** | a DeepSeek API key | pay per request |
| **Gemini API** | a Google AI Studio API key | pay per request |

- For the subscription options the app starts the program that is already on your computer and
  never sees your password; the *Sign in* button opens that program's own sign-in.
- An API key is typed into the settings once. It is stored on your computer only, encrypted with
  your Windows account (DPAPI); it is never shown again, never written to the log and never sent
  anywhere except to the service it belongs to.
- If a service cannot be reached from your network, set an HTTP proxy in the settings and switch
  it on for that connection.
- *Check connection* asks the service for its list of models: free of charge, and it tells you
  whether the key works.

**What has been tested.** The built-in reading was made and measured on real screenshots of one
account (Russian client, 2560×1440): 240 screenshots, 4,405 tiles. Every name and every number
came out the same as what had been entered from those screenshots before — except four tiles, and
on those it was the earlier AI reading that had been wrong — and not one tile had to be asked
about. On a second account at 1920×1080 (36 screenshots, 672 tiles) every tile the app read on its
own was right, and since 1.3.2 none had to go to the review step (29 in 1.3.1). Other screen sizes, interface themes and game
languages have not been tried on real screenshots: there more tiles may go to the review step, and
if they are too many, let the AI
connection read the Prime parts. Reading through Claude Code was checked on real screenshots too
(the same client: 51 screenshots, every part matched; the Riven Mod and relic screens — one
screenshot of each). The other five connections are covered by
automated tests against the documented request and answer formats, but have not been run against
real accounts yet. If something reads wrong, please [open an issue](https://github.com/nazdrec/PrimeLedger/issues) with the screenshot.

## Update your inventory

1. In the game open *Inventory → Sell*, choose the *Prime Parts* category (or search for "prime")
   and press **F6** on every screen of the list. Scroll three rows at a time: the cut-off bottom
   row must become the top row. Keep the cursor to the right of the list. The game saves the
   screenshots to `Pictures\Warframe` by itself. The Foundry (search "prime") needs to be shot
   only once — it is used just for the "Mastered" marks, and it is read by the AI connection.
2. In the app open **Update inventory** and press **Add**: it finds the new game screenshots.
   You can also paste a screenshot with **Ctrl+V** anywhere in the window, drag files in, or pick them.
3. The app compares neighbouring screenshots at once. If you scrolled more than three rows it shows
   between which screenshots the list does not join (they are outlined in red); go back to that
   place in the game, press F6 again and add the screenshot — the order does not matter. It also
   warns when the list was not shot from its start or to its end.
4. Press **Recognize**. Check what was found and press *Add to Inventory*. In the "This is my whole
   list" mode you see which parts would disappear before anything is written. A line the app is
   not sure about is shown with the tile it was read from: the number can be put right on the
   spot, and the part picked from the catalog.

**Screenshots with hints.** In the same dialog press *Turn hints on* and switch to the game. After
every F6 the app picks the screenshot up by itself and checks that it continues the previous one:
a short sound means all is well, three low ones mean a row was skipped — go one screen back and
press F6 again. The sound can be switched off.

**Riven mods and relics.** These two tabs have a button of their own, *Update from screenshots*.
For Riven Mods, open the list of mods in the game so that the Riven Mods are on the screen and press
F6 (every screen of the list, if they do not fit on one). For relics, go where you shoot the Prime
parts — *Inventory → Sell* — choose the *Relics* category and press F6 on every screen of the list,
scrolling three rows at a time; a tile that is on two screenshots is counted once. The screenshots
wait in folders of their own and are read by the AI connection.

![PrimeLedger: Void Relics ranked by what refining them to Radiant adds to one opening](docs/screenshot-relics.png)

Any number can be corrected by hand on the *All parts* tab, and a mastery mark by clicking it.
A sold set is easiest to take off the list with the *Sold…* button in its row.

## Why this does not break the rules

- The app **does not touch the game**: it does not read its memory, does not intercept traffic,
  does not call its servers and presses nothing in it. The game can be closed.
- It works only with pictures you made yourself and with public data: the public warframe.market
  API and the official drop tables page of Digital Extremes.
- Requests to warframe.market go one at a time, at most two per second (the site allows three),
  and answers are cached. The app places no orders and sends nothing to the game chat: messages
  to sellers are copied by you. A message keeps the site's own format and names the app, as the
  site's API rules ask.
- The prices of Riven Mods come from the site's auctions (it calls them contracts), which have a limit
  of their own: 10 requests a minute. The app makes one such request in 8 seconds and keeps the
  answers for an hour.
- "Screenshots with hints" reads only the files the game has already saved to its own screenshot folder.
  The app does not capture the screen, presses no keys and has no contact with the game.
- The app cannot see a trade: the journal of sales is what you marked yourself with the "Sold"
  button, and a purchase is what you marked with "Bought".
- The built-in reading of Prime parts works on your computer (the built-in recogniser and the text
  recognition of Windows): those screenshots are sent nowhere. The usage data collection that ONNX
  Runtime has is switched off by the app. A screenshot read by an AI model goes only to the
  service you connected yourself.
- When Claude Code or Codex reads a screenshot it runs in a restricted mode: it can only look at
  the pictures in a temporary folder, cannot run commands and cannot reach other files.
- On start the app asks the project's page on GitHub once whether a newer version is out (this
  can be switched off in the settings). It downloads and installs nothing by itself.

Digital Extremes' position on third-party software is that any of it is used at your own risk;
read it yourself: [Third-Party Software and You](https://support.warframe.com/hc/en-us/articles/360030014351-Third-Party-Software-and-You),
[EULA](https://www.warframe.com/eula). warframe.market: [Terms of Service, section 11 "API"](https://warframe.market/tos).

This project is not affiliated with Digital Extremes or warframe.market.

## How the numbers are made

- **Price** — the lowest sell price of the whole set among players who are in the game right now (PC).
- **Price over 3 months** — closed deals of the last 90 days: the average of the first 14 days
  against the last 14; a change under 10 % counts as stable.
- **Vaulted** — "yes" when no relic with the set's parts drops in missions now (official drop tables).
- **Complete set** — by the set's composition on warframe.market: a part needed twice is counted twice.
  Akbronco, Aklex, Akmagnus and Akvasto Prime are a special case: the market's set is only the
  Blueprint and the Link, while the Foundry also takes two built pistols (Bronco, Lex, Magnus or
  Vasto Prime — a set of their own). The app counts and prices such a set the way it is traded and
  shows next to it what building the weapon takes on top.
- **To buy** (Almost complete) — what the missing parts cost from the cheapest sellers who are in the
  game: three of one part are the three cheapest offers, not three times the lowest price. **Sets
  bring** — the lowest price of the finished set times the number of sets; **Purchase profit** — what
  the new sets bring less what is spent. The list shows the prices the market named last (old ones
  are dimmed); sets with a goal are asked about anew by themselves, the rest with one button.
- **Ducats per platinum** — the ducats of all parts of a set divided by the price of its cheapest in-game seller.
- **Mastery** — only from your screenshots or your own marks: Digital Extremes has no public account data.
- **Bottom of the market** (Riven Mods) — the lowest buyout price among the Riven Mods for the same
  weapon listed on warframe.market, and next to it the lowest among sellers who are in the game or on
  the site. It is not an appraisal of your mod: its stats are not taken into account.
- **After refinement** (Relics) — one opening is valued as the prices of the six rewards by their
  chances (the rare reward: 2 % in an intact relic, 10 % in a radiant one; the contents come from the
  official drop tables); the column shows how much more a radiant relic brings than the relic as it
  is. The list is ordered by this gain per 100 Void Traces; relics that no longer drop get 30 % on
  top, relics from special sources 15 %. The figures are for opening alone.

The same explanations are in the app, under *How it is calculated and where the data comes from*.

## Run from source, build the exe

Python 3.11+ on Windows.

```powershell
pip install -r requirements.txt
```

```powershell
python app.py
```

```powershell
python -m unittest discover -s tests
```

```powershell
python tools/build_exe.py
```

The build creates its own environment in `.build/venv`, makes `dist/PrimeLedger.exe` and then opens
the exe to check that nothing but the program is inside (no data, no settings, no keys).
`python tools/release_check.py` lists what would be published and looks for personal data in it;
`python tools/make_release.py` collects the files of the repository and the exe in `release/`.

## Translations

The texts are written in Russian in the code and translated in `web/i18n/<lang>.json`. The
translations were made by an AI model and have not been reviewed by native speakers — corrections
are welcome. `python tools/i18n_keys.py` shows missing or broken entries.

## License

[MIT](LICENSE). The exe also contains Python and a few libraries under their own licenses; their
texts are packed into it and shown in the app: *Settings → Licenses*. The PaddleOCR model in
`primesets/models` is fine-tuned on the game's item captions and stays under its Apache 2.0 license;
what was changed and where the original is — in `SOURCE.txt` beside it (with `LICENSE.txt`).
