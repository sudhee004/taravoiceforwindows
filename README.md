# Tara Voice for Windows

A hands-free Windows desktop assistant with a small white listening circle. This is an early **source preview**. Speech accuracy depends on the microphone, room and Windows English recognizer. Test with non-sensitive windows first.

![Animated preview of Tara's listening, thinking, working, review, error, requested and verified indicators](docs/states.gif)

## Download and start

1. Use Windows 11 x64. Install [64-bit Python 3.13](https://www.python.org/downloads/windows/) and the Windows English speech recognition feature. Make sure Windows allows desktop apps to access your microphone.
2. [Download the source ZIP](https://github.com/sudhee004/taravoiceforwindows/archive/refs/heads/main.zip) and extract it to a writable folder. Open PowerShell in the extracted folder that contains `Start Tara.cmd`.
3. Review and run the setup script below. The first setup uses the internet to install Python dependencies into a local environment. It does not change your microphone settings.
4. Double-click **Start Tara.cmd**. Normal launch turns on the microphone. Wait for the mint ring and say **Open Notepad**.

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Setup-Tara.ps1
```

## Try it

| Say | What to expect |
|---|---|
| Open Notepad | Requests Windows Notepad. |
| Open Gmail in Chrome | Uses an installed browser. Sign in yourself. |
| Next tab / Previous tab | Changes the selected tab in a supported foreground browser. |
| Split screen Chrome on the left and Brave on the right | Arranges two installed apps. |
| Restore layout | Restores the last saved window positions where possible. |
| Take a screenshot | Shows a review prompt before saving the active window. |
| Show activity / Hide activity | Opens or hides the optional diagnostic panel. |

The circle stays ready after ordinary pauses. **Stop** cancels current work. **Go to sleep** waits for **Hey Tara**. **Stop listening** mutes the microphone. Click the circle to resume or right-click it for **Quit Tara**. Windows sign-in startup is optional. A blue arrow acknowledges a request to Windows and a green check indicates a verified result.

## Privacy and limits

- Anyone nearby can give commands while Tara is listening. Background audio can be misheard. Mute for private conversations. Do not dictate passwords or codes.
- Core speech and ordinary local actions use Windows on-device recognition without an AI subscription. Websites need connectivity. External services may sync their own data.
- This checkpoint does not include personal recordings, models, account credentials, a packaged installer or prebuilt binaries. The optional offline neural speech recognizer, AI planner and visual client need additional local components. The setup script installs the core desktop version only. The Gmail companion is experimental and separate.
- Recognition is imperfect. Review important operations and use the circle's stop control if a spoken stop is missed. Keep this preview supervised.

## Development

Source is in `Tara/app` and fixture tests are in `Tara/tests`. After setup, run a basic offline routing check from the project root.

```powershell
Push-Location .\Tara\app
..\..\.tara-runtime\Scripts\python.exe -B -m unittest discover -s ..\tests -p test_route.py
Pop-Location
```

The full `Test-Tara.ps1` and `Build-NativeReference.ps1` scripts assume the separate developer runtimes, native toolchain and model files are present. They are not required for the core launcher. Some checks use synthetic voices and offscreen windows. These do not measure accuracy with a real microphone.

### Third-party notices

The optional native integration is based on [Freefall](https://github.com/walidboulanouar/freefall/tree/307266048d244255a2cdff363296aaa06a07025c). Its [MIT notice](notices/Freefall-MIT.txt) is retained. The native patch and additional integration sources are in `native/`. For native development, check out the linked revision under `freefall/`, apply `native/windows.patch` there, then overlay `native/clients/` on its `clients/` folder. Python, Qt for Python and separately acquired models have their own terms.
