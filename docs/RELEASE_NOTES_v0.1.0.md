# HoloPet v0.1.0 — first public release (Windows)

Your own little 3D furry companion that runs entirely on your PC.

## What's in it
- Four pets: Luna (fox), Chloe (cat), Baekho (white tiger), Lycan (wolf)
- Rigged 3D bodies: tail, ears, breathing and gaze follow the pet's mood
- Each pet has its own North American English voice (Kokoro, local), with Windows/Edge voices as a fallback
- Long-term memory per pet: type `remember: ...`; **Memory & data** shows and deletes everything
- Skin packs: make, share and install new pets without touching code (`tools/skin_pack.py`)
- Local only: the app listens on 127.0.0.1 and never sends your chats anywhere

## Install
1. Unzip `HoloPet-v0.1.0-win64.zip`.
2. Run `Get-Models.bat` once (downloads 0.9 to 2.6 GB).
3. Run `Start-HoloPet.bat`.

Already running LM Studio or llama-server on port 1234? HoloPet uses it, and you can skip the language model download.

## Requirements
Windows 10 or 11 (64-bit), 8 GB RAM (16 GB for the bigger brain), about 4 GB of free disk. A GPU helps but isn't required.

## Known limits
- English only in this release. Windows only.
- The small model is quick but sometimes forgets details or repeats itself; the 4B model is noticeably better.
- The first reply after start can take a few seconds while the model loads.
- Only one pet's 3D model has two moving arms (Lycan); the others move tail, ears, head and body.

## Safety
HoloPet tells you it's an AI, is not meant for anyone under 13, and answers mentions of suicide or self-harm with the 988 Suicide & Crisis Lifeline (call or text 988 in the US and Canada) instead of role-play.

SHA256 of the zip: see `HoloPet-v0.1.0-win64.zip.sha256.txt`.
