#!/bin/bash
# Builds "Ken Burns Maker.app" on this Mac. Run it once.
set -e
cd "$(dirname "$0")"
APP="Ken Burns Maker.app"

if ! /usr/bin/python3 -c "print()" >/dev/null 2>&1; then
  echo "Python 3 is needed. macOS will now offer to install Apple's Command Line Tools."
  echo "Accept, wait for it to finish, then run this file again."
  xcode-select --install || true
  exit 1
fi

if ! command -v ffmpeg >/dev/null && [ ! -x /opt/homebrew/bin/ffmpeg ] && [ ! -x /usr/local/bin/ffmpeg ]; then
  echo "Note: the DaVinci Resolve mode and the upscaler need ffmpeg. Install it with:  brew install ffmpeg"
  echo "(The Final Cut Pro mode works without it.)"
  echo ""
fi

rm -rf "$APP"
osacompile -o "$APP" <<'APPLESCRIPT'
on run
	set f to choose file with prompt "Choose a timing file (.md), or a 720p clip to upscale" of type {"md", "markdown", "txt", "public.plain-text", "public.movie"}
	process(f)
end run

on open droppedItems
	repeat with f in droppedItems
		process(f)
	end repeat
end open

on process(f)
	set mdPath to POSIX path of f
	set lowerPath to do shell script "echo " & quoted form of mdPath & " | tr '[:upper:]' '[:lower:]'"
	if lowerPath ends with ".mp4" or lowerPath ends with ".mov" or lowerPath ends with ".m4v" then
		upscaleClip(mdPath)
		return
	end if
	set scriptPath to POSIX path of (path to me) & "Contents/Resources/kenburns.py"
	set editor to button returned of (display dialog "Which editor is this for?" & return & return & "Final Cut Pro: moves are added as keyframes, nothing to render." & return & "DaVinci Resolve / other: each image is rendered as a moving 1080p clip, plus a timeline to import." buttons {"Cancel", "DaVinci Resolve / other", "Final Cut Pro"} default button "DaVinci Resolve / other" cancel button "Cancel" with title "Ken Burns Maker")
	if editor is "Final Cut Pro" then
		set modeFlag to ""
	else
		set modeFlag to " --clips"
	end if
	set choice to button returned of (display dialog "How strong should the moves be?" buttons {"Subtle", "Normal", "Strong"} default button "Normal" with title "Ken Burns Maker")
	set strength to do shell script "echo " & quoted form of choice & " | tr '[:upper:]' '[:lower:]'"
	try
		set out to do shell script "/usr/bin/python3 " & quoted form of scriptPath & " " & quoted form of mdPath & " --strength " & strength & modeFlag & " 2>&1"
	on error errMsg
		display dialog errMsg buttons {"OK"} default button "OK" with title "Ken Burns Maker" with icon stop
		return
	end try
	set fcpxml to last paragraph of out
	set summary to first paragraph of out
	if modeFlag is not "" then
		display dialog summary & return & return & "The clips are in a folder next to your timing file." & return & return & "In DaVinci Resolve: File > Import > Timeline, and pick the file ending in \"timeline.fcpxml\". Or just drag the clips folder into your project." buttons {"Show in Finder"} default button "Show in Finder" with title "Ken Burns Maker"
		do shell script "open -R " & quoted form of fcpxml
		return
	end if
	set b to button returned of (display dialog summary & return & return & "Saved next to your timing file." buttons {"Show in Finder", "Open in Final Cut Pro"} default button "Open in Final Cut Pro" with title "Ken Burns Maker")
	if b is "Open in Final Cut Pro" then
		do shell script "open -a 'Final Cut Pro' " & quoted form of fcpxml
	else
		do shell script "open -R " & quoted form of fcpxml
	end if
end process

on upscaleClip(clipPath)
	set upPath to POSIX path of (path to me) & "Contents/Resources/upscale.py"
	set look to button returned of (display dialog "Upscale this clip from 720p to 1080p?" & return & return & "Clips must be 6 seconds or shorter. It takes a few minutes." buttons {"Cancel", "Realistic footage", "Illustrated / cartoon"} default button "Illustrated / cartoon" cancel button "Cancel" with title "Ken Burns Maker")
	if look is "Realistic footage" then
		set modelFlag to " --model photo"
	else
		set modelFlag to " --model anime"
	end if
	try
		set out to do shell script "/usr/bin/python3 " & quoted form of upPath & " " & quoted form of clipPath & modelFlag & " 2>&1"
	on error errMsg
		display dialog errMsg buttons {"OK"} default button "OK" with title "Ken Burns Maker" with icon stop
		return
	end try
	display dialog out & return & return & "Saved next to the original. If your timing table lists the 720p clip, the app uses the 1080p copy automatically." buttons {"Show in Finder"} default button "Show in Finder" with title "Ken Burns Maker"
	do shell script "open -R " & quoted form of clipPath
end upscaleClip
APPLESCRIPT

cp kenburns.py upscale.py "$APP/Contents/Resources/"

# AI upscaler (Real-ESRGAN, free and open source), downloaded once into tools/
ESR="tools/realesrgan"
if [ ! -x "$ESR/realesrgan-ncnn-vulkan" ]; then
  echo "Downloading the AI upscaler (about 50 MB)..."
  mkdir -p tools
  curl -fL --progress-bar -o tools/esrgan.zip \
    "https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.5.0/realesrgan-ncnn-vulkan-20220424-macos.zip" \
    && mkdir -p "$ESR" && unzip -qo tools/esrgan.zip -d "$ESR" && rm -f tools/esrgan.zip \
    && chmod +x "$ESR/realesrgan-ncnn-vulkan" \
    || echo "Couldn't download the upscaler. Everything else works; run this again later to retry."
fi
if [ -x "$ESR/realesrgan-ncnn-vulkan" ]; then
  mkdir -p "$APP/Contents/Resources/realesrgan"
  cp -R "$ESR/realesrgan-ncnn-vulkan" "$ESR/models" "$APP/Contents/Resources/realesrgan/"
fi
echo ""
echo "Done. \"$APP\" is in this folder. Drag it to Applications or your Dock."
open -R "$APP"
