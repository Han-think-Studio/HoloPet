# HoloPet

**A tiny 3D furry companion that lives on your desktop, remembers you, and talks back in a real voice. 100% local, free, private.**

![HoloPet: four pets whose tails, ears and breathing follow their mood](docs/media/holopet-3d.gif)

HoloPet is a desk pet you chat with. Each pet has its own personality, a rigged 3D body that reacts to how it feels (tail wags, ear droops, breathing speeds up), long-term memory of what you tell it, and its own North American English voice. Everything runs on your own computer: no account, no cloud, no subscription.

- **Four pets included:** Luna the fox, Chloe the cat, Baekho the white tiger and Lycan the wolf. Friendly companions, no romance.
- **Runs on your PC:** a small open model through llama.cpp (works on Intel Arc, AMD and NVIDIA GPUs, or CPU). Already use LM Studio or another server on port 1234? HoloPet uses it.
- **Real voices:** each pet has its own US English voice (Kokoro, runs locally). Without it, HoloPet uses your Windows/Edge voices.
- **Remembers you:** say `remember: I have a cat named Mochi` and the pet keeps it. One button deletes everything.
- **Skins:** a skin pack is one folder or zip with a character card, lore, look, voice and colors. Make your own, share it, install other people's with one command.
- **Safe by design:** it says it's an AI, it isn't for kids under 13, and if someone mentions self-harm it points to the 988 Lifeline instead of role-playing.

## Install (Windows 10/11)

1. Download `HoloPet-v0.1.0-win64.zip` from [Releases](../../releases) and unzip it anywhere.
2. Double-click **`Get-Models.bat`** once. It downloads the pet brain (0.8 GB or 2.5 GB, you choose) and the voices.
3. Double-click **`Start-HoloPet.bat`**. HoloPet opens in its own window.

Nothing is installed system-wide. To uninstall, delete the folder.

<details><summary>Run from source instead</summary>

```powershell
git clone https://github.com/Han-think-Studio/HoloPet; cd HoloPet
py -3.12 -m venv .venv; .\.venv\Scripts\python.exe -m pip install -r requirements-release.txt
.\Get-Models.bat
.\Start-HoloPet.bat
```
</details>

## Make your own pet (skin packs)

```powershell
runtime\python\python.exe tools\skin_pack.py new mint_rabbit --name Mint --species rabbit --look-from chloe_cat
runtime\python\python.exe tools\skin_pack.py check skins\mint_rabbit
runtime\python\python.exe tools\skin_pack.py install skins\mint_rabbit
```
Format and rules: [docs/SKIN_PACK.md](docs/SKIN_PACK.md). Public packs must be SFW.

## Support HoloPet

HoloPet is a solo indie project. If it made you smile, sponsoring keeps it going: better voices, more pets, a Mac version.

- GitHub Sponsors: *coming soon*
- Ko-fi: *coming soon*

The app itself will stay free. Sponsors may get early access to new skin packs.

## Roadmap

- v0.1: local English desktop app, 4 pets, voices, memory, skin packs (this release)
- Next: more skin packs, a transparent always-on-top pet window, a Mac build
- Later: an optional hosted version for people without a strong PC

## License

- Code: [GNU AGPL-3.0](LICENSE). If you change HoloPet and share it, or run it as an online service, you must share your changed source under the same license.
- Character art and data (`images/`, `characters/`, `lorebooks/`, `voices/`): [CC BY-NC 4.0](LICENSE-ASSETS.md). Free for non-commercial use with credit.
- Skin packs keep their own license in their `skin.json`.
- Third-party parts and their licenses: [docs/THIRD_PARTY_NOTICES.md](docs/THIRD_PARTY_NOTICES.md).

한국어 문서: [docs/README.ko.md](docs/README.ko.md)
