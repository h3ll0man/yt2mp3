YouTube -> MP3  (standalone macOS app, Apple Silicon)
=====================================================

FIRST LAUNCH -- IMPORTANT
-------------------------
This app is ad-hoc signed but not notarized by Apple, so macOS will
refuse to open it the normal way the first time. Double-clicking it
will show "cannot be opened because it is from an unidentified
developer" or "is damaged and should be moved to the Bin". That is
Gatekeeper, not a broken download.

Do this once:
1. Unzip this folder (e.g. to your Desktop or Applications).
2. RIGHT-CLICK (or Control-click) yt2mp3.app and choose "Open".
3. In the dialog that appears, click "Open" again.

After that, it opens normally by double-click, forever.

If step 2 still fails (macOS Sequoia and later are stricter), open
Terminal and run this once, adjusting the path to where you put it:

    xattr -dr com.apple.quarantine /Applications/yt2mp3.app

You can also allow it under System Settings -> Privacy & Security,
where a message about yt2mp3 appears just after you tried to open it;
click "Open Anyway".

HOW TO USE
----------
1. Open yt2mp3.app (see "First launch" above).
2. Add one or more YouTube links to the queue, pick the MP3 quality
   and a save folder, then click "Extract MP3".

SPLITTING LONG VIDEOS INTO TRACKS
---------------------------------
If a video has chapters -- or a timestamped tracklist in its
description or pinned comment -- a preview window appears. There you
can edit the track titles, untick tracks you don't want, and choose
"Extract as tracks" or "Extract as single file". Track files are
saved to a subfolder named after the video, e.g.
  <save folder>/<Video Title>/01 - <Track Title>.mp3

MANUAL SPLITTING ("Split by tracklist..." button)
-------------------------------------------------
Sometimes YouTube hides comments from your session (they show as 0),
so the app cannot auto-detect a tracklist. Use the
"Split by tracklist..." button instead: paste the timestamped
tracklist yourself (e.g. copy it from the pinned comment). Each line
should look like "00:04:25 Song Title". The same editable preview
dialog then appears so you can adjust titles, untick tracks, and
extract. This never depends on YouTube's comment API.

IF THE AUDIO COMES OUT MOSTLY SILENT
------------------------------------
Some videos ship many alternate audio tracks (auto-dubbed languages).
On those, YouTube sometimes marks a broken, half-bitrate stream as the
"original" track, and downloaders pick it by mistake -- giving you a
few seconds of sound, then silence, on a loop.

This app sorts audio tracks by bitrate first, so the real track wins
and the periodic silence is gone. Nothing for you to configure. If
audio still comes out mostly silent, the app warns you.

IF AN EXTRACTION FAILS
----------------------
1. YouTube requires solving a JavaScript "challenge" before it hands
   over real audio; otherwise you get a "format not available" error.
   That is handled for you: this app bundles node plus the solver
   scripts inside yt2mp3.app, so there is nothing to install.
2. If a video still fails, it may simply be restricted: private,
   members-only, age-restricted and region-blocked videos cannot be
   extracted.

No YouTube account, login or cookie setup is needed.

That's it -- no Python, no Node, no Homebrew and no ffmpeg install
required. ffmpeg, ffprobe and node are bundled inside the app, so do
not separate or "clean up" anything inside yt2mp3.app.

NOTES
-----
- This build is for Apple Silicon (M1/M2/M3/M4) Macs.
- Only download content you have the right to. Respect YouTube's
  Terms of Service and applicable copyright law.
