# HoloPet skin packs (`holopet-skin/1`)

A skin pack is one pet in one folder or `.zip`: who it is, what it knows, how it looks, how it sounds and which colors the app uses. Installing a pack never changes HoloPet's code.

## Layout
```
mint_rabbit/
  skin.json        required: manifest (below)
  card.json        required: chara_card_v2 card (desktop app, any language)
  card_en.json     English card for the English app (recommended)
  lorebook.json    {"entries": [{"keys": ["tea"], "content": "..."}]}
  voice.json       voice-cloning preset; its ref_wav points inside voice/
  voice/           reference audio (.wav)
  images/          the pet's own art and 3D (same layout as images/<key>/ in the repo)
  preview.png      picture for galleries
  LICENSE.txt      the pack's license text
```
No `images/` folder? Set `look_from` to an installed pet and the pack borrows its look (like the example `skins/mint_rabbit`, which borrows Chloe).

## `skin.json`
```json
{
  "format": "holopet-skin/1",
  "key": "mint_rabbit",
  "name": "Mint",
  "version": "1.0.0",
  "author": "your name",
  "license": "CC-BY-4.0",
  "rating": "sfw",
  "description": "A calm rabbit friend who likes tea and rainy days.",
  "languages": ["ko", "en"],
  "look_from": "chloe_cat",
  "price": "free",
  "theme": {"accent": "#3fb68b", "bg": "#0f1714", "panel": "#17221d", "line": "#284036", "text": "#e8f3ee", "dim": "#8fa79b"}
}
```
- `key`: lowercase letters, numbers and `_`, 2 to 32 characters, starting with a letter.
- `rating`: must be `sfw`. Packs with other ratings are refused.
- `theme`: any of `accent bg panel line text dim`, each `#rrggbb`.

## Voice for the English app
In `card_en.json`, `data.extensions.voice_en` picks the pet's voice:
```json
"voice_en": {"kokoro": "af_aoede", "speed": 1.0,
             "browser": {"prefer": ["Michelle", "Jenny", "Zira"], "pitch": 1.1, "rate": 0.98}}
```
`kokoro` is a Kokoro voice name (`af_*` American female, `am_*` American male). `browser` is the fallback when Kokoro isn't installed: the first en-US voice whose name contains one of the words.

## Rules the checker enforces
Only `.json .png .jpg .jpeg .webp .gif .glb .webm .mp4 .wav .mp3 .ogg .txt .md` files; no `..` or absolute paths; no symbolic links; at most 4000 files, 400 MB in total and 150 MB per file.

## Commands
```powershell
runtime\python\python.exe tools\skin_pack.py new mint_rabbit --name Mint --species rabbit --look-from chloe_cat
runtime\python\python.exe tools\skin_pack.py check skins\mint_rabbit
runtime\python\python.exe tools\skin_pack.py install mint_rabbit-1.0.0.holopet-skin.zip
runtime\python\python.exe tools\skin_pack.py pack luna_fox --author "you" --license CC-BY-NC-4.0
runtime\python\python.exe tools\skin_pack.py list
runtime\python\python.exe tools\skin_pack.py uninstall mint_rabbit
```
Restart HoloPet after installing or removing a pack. Built-in pets can't be uninstalled with the tool.
