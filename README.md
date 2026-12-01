# RedPanda Macro

A macro recorder and reward tracker for **AOTR (Attack on Titan Revolution)** on Roblox (Windows 10/11).

It plays your recorded macro over and over, reads the result screen after each run, and keeps count of every reward you get, with your odds for female raids, colossal raids and missions.

## Download

1. Go to the **[Releases](../../releases)** page and download `RedPandaMacro-v1.0.zip`.
2. Extract it anywhere. Keep the `images` and `macros` folders next to `RedPandaMacro.exe`.
3. Run `RedPandaMacro.exe`.

Windows or your antivirus may warn about an unknown publisher. Programs built with PyInstaller often trigger this, and a macro tool makes it more likely. The full source is in this repository, and you can build it yourself (see below).

## Features

- **Reward tracking:** reads the result screen and counts every reward, including the number on each stack. Gold, Exp and Gems are read as amounts.
- **Odds:** shows how often you get each reward, separately for female raids, colossal raids and missions.
- **History:** every session, win rate, games played, and gold and gems earned.
- **Built-in macros:** Female Raids, Outskirts, Outskirts Shiki, No B.A Outskirts and Colossal Raids.
- **Record your own macro** and import or export macros to share them.
- **Overlay:** a small always-on-top window showing your session rewards.
- **Discord alerts and summaries:** a DM when you get an item you switched on, a summary of your rewards every few minutes or hours, and a message if the macro seems stuck.

## Quick start

1. Open Roblox and get the game window to the size you want to play at.
2. Pick a macro on the **Macro** page, or record your own.
3. Press **Start** (default **F4**).

Default hotkeys (change them in Settings): **F4** start, **F5** pause or resume, **F6** stop, **F7** overlay, **F8** record.

Clicks are stored as a percentage of the Roblox window, so a macro works at other window sizes. Keep the game window visible and not minimised while it runs.

## Settings worth knowing

- **Number keys (1-5):** if your number row types other characters (for example, on a French keyboard), set your own keys in Settings so recorded macros press the right ones.
- **Discord:** enter your Discord user ID in Settings. You need to be in the Discord server to receive messages.
- **Alerts:** each reward can be switched on or off for alerts. New rewards start with alerts off.

## Troubleshooting

- **Rewards aren't counted:** make sure the result screen is fully visible and not covered by another window. Use **Test detection** in Settings to check what it can see.
- **Macro clicks miss:** the Roblox window must be visible and in front. Don't minimise it.
- **The screen turns off and counting stops:** turn off screen sleep in Windows power settings while the macro is running.
- **Antivirus removes the exe:** add an exception for the folder.

## Building from source

Requires Python 3.12 on Windows.

```
python -m pip install customtkinter opencv-python mss numpy pydirectinput pynput pillow rapidocr-onnxruntime pyinstaller
python tracker_recorder.py
```

To build the exe:

```
python -m PyInstaller --noconfirm --onefile --windowed --icon icon.ico --name RedPandaMacro --collect-all customtkinter --collect-all rapidocr_onnxruntime tracker_recorder.py
```

The exe appears in `dist`. Put it next to the `images` and `macros` folders to run it.

## Licence

[GNU GPL v3](LICENSE). You can use, share and change this program, but any version you share must stay open source under the same licence.
