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
  echo "Note: the DaVinci Resolve mode needs ffmpeg. Install it with:  brew install ffmpeg"
  echo "(The Final Cut Pro mode works without it.)"
  echo ""
fi

rm -rf "$APP"
osacompile -o "$APP" <<'APPLESCRIPT'
on run
	set f to choose file with prompt "Choose your timing file (.md)" of type {"md", "markdown", "txt", "public.plain-text"}
	process(f)
end run

on open droppedItems
	repeat with f in droppedItems
		process(f)
	end repeat
end open

on process(f)
	set mdPath to POSIX path of f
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
APPLESCRIPT

cp kenburns.py "$APP/Contents/Resources/kenburns.py"
echo ""
echo "Done. \"$APP\" is in this folder. Drag it to Applications or your Dock."
open -R "$APP"
