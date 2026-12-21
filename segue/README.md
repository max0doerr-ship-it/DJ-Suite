<img src="docs/icon.png" width="96" alt="">

# Segue: live mix suggestions for Serato DJ Pro

A small local app. It watches Serato DJ Pro, and whenever a track is played it ranks
the rest of your library by how well each one would mix in next. Key, BPM, energy and
genre each count toward the score, and each can be switched on as a filter.

## Run it

**Windows (Serato DJ Pro 3.x):**

1. Download `Segue-Setup.cmd` and double-click it. If your browser asks, choose **Keep**.
2. If Windows shows "Windows protected your PC", click **More info**, then **Run anyway**.
   This happens because the file is new to Windows, not because something is wrong.
3. The first run installs Python and the floating-window add-on, which takes a couple of
   minutes. The app goes in `%LOCALAPPDATA%\Segue`, and a **Segue** shortcut appears on
   your desktop. Use that shortcut from then on.

**Updates:** the app checks this repo for a new version every time it opens and installs
it by itself. The repo is private, so the app needs a read-only key once:

1. Open https://github.com/settings/personal-access-tokens/new.
2. Name it `Segue updates`. Under **Repository access**, pick **Only select repositories**
   and choose `AI-DJ`. Under **Permissions → Repository permissions**, set **Contents** to
   **Read-only**. Pick the longest expiry allowed, then click **Generate token** and copy it.
3. In the Segue panel, click the sliders icon, paste the key under **Updates** and click **Save**.

The app finds your `_Serato_` folder even if OneDrive has moved your Music folder. It also
adds tracks from external drives that have their own `_Serato_` folder. If something goes
wrong, the details are in `segue.log` in the same folder.

**From a terminal (Mac or Windows):**

```
cd ai-dj
python3 -m pip install pywebview   # once, for the floating panel (Windows: py -m pip ...)
python3 -m ai_dj                   # Windows: py -m ai_dj
```

A small "Segue" panel opens in the top-right corner and stays on top of Serato. Drag it
by its title bar. The yellow button collapses it to just the title bar, and the red one
quits. On a Mac the panel has a frosted-glass background. It follows your system's
light or dark mode, and it remembers your filter choices.

Without pywebview, or with `--browser`, the same UI opens in a browser tab instead.
It finds Serato's data in the standard places. If your Serato folder lives somewhere else,
point to it with `--serato-dir "/path/to/_Serato_"` (Serato 3) or
`--serato4-dir "/path/to/Serato/Library"` (Serato 4).

Run the tests with `python3 -m unittest tests.test_ai_dj -v`.

## How it works

| Piece | Where it comes from |
|---|---|
| Now playing | Serato's own play history, which it updates as you play. On Serato 3.x and earlier this is `Music/_Serato_/History/Sessions/*.session`. On Serato 4.x it is the `history_entry` table in `Serato/Library/master.sqlite`. The app checks every 2 seconds and only re-reads when the file changes. It opens everything read-only and never writes to Serato. |
| Library | `Music/_Serato_/database V2` (title, artist, genre, BPM, key, comment). On Serato 4 without that file, it falls back to reading the `asset` table. |
| Key | Serato's key tag, converted to Camelot. Same key, ±1 on the wheel and relative major/minor score highest. A +2 jump and a diagonal move score lower. |
| BPM | Within ±6% by default (adjustable), and half or double time also counts. |
| Energy | Serato doesn't store energy. The app reads Mixed In Key style energy (`Energy 6` or `8A - 6`) from the comment or grouping tag. If the playing track has no energy value, the energy filter is skipped. |
| Genre | Matches genre words, so "Tech House" partly matches "House". |

Tracks you have already played this session are left out of the suggestions.

### Learning your style

Every set you've played is saved in `_Serato_/History/Sessions`. Each pair of tracks you
played back to back is a transition you chose, and the app learns from all of them, by
itself, every time Serato saves a set:

- **Tracks that go together in your sets** count most: what you played within a few tracks
  of the playing one (labeled "Often in your sets with this"), how many sets the two share,
  what goes with the last few tracks tonight ("Goes with tonight's tracks") and what's in
  your last few sets ("In your recent sets"). Recent sets count more than old ones: a set
  ten sets back counts half.
- **Transitions you've played before** get a bonus of +0.08 per time, up to +0.15, and are
  labeled "You've played this next 3×". Two tracks you've played within a few tracks of each
  other pass the key and BPM filters, since you've evidently mixed them.
- **Your habits:** how you usually move around the key wheel, how big your BPM jumps are and
  which way you shift the energy. A candidate scores higher the more its move looks like
  yours, labeled for example "Your usual: one key step". This needs at least 8 transitions.
- **How much key matters to you:** if your sets are in key barely more often than chance,
  key counts for a quarter of its usual weight in the scores (and the key habits with it).
  A DJ who mixes in key keeps the full weight.

A track your sets don't know keeps the score key, BPM, energy and genre give it; what your
sets say lifts a track on top of that. Above 90% the shown match eases toward 100%, so the
order still shows. A freshly loaded stream that Serato hasn't analysed yet still gets
suggestions if it's in your past sets.

How this was tuned: replaying Max's last 70 sets (about 1,700 transitions, each scored with
only the sets before it), the track he actually played next was in the top 25 suggestions
37% of the time instead of 12%, and the top pick 6.5% instead of 2%. Key and the shape of
Serato's waveforms predicted almost nothing for him; tempo and his own sets did.

The **Style** pill switches all of this off. It relearns automatically when Serato saves a
new set.

### Set prep

The **Set prep** tab puts a Serato crate into a running order before a gig. Pick a crate
and an energy shape:

- **Peak:** warm up, build to a peak about three quarters of the way in, then ease off.
- **Build:** keep rising to the end.
- **Flow:** no shape, just the smoothest transitions.

Every pair of tracks is scored with the same rules as live suggestions (key, BPM, energy,
genre and your style). A transition that breaks a switched-on filter is shown as a red
"clash" rather than leaving the track out, since a crate doesn't always have a perfect path.
Energy comes from Mixed In Key tags; when most tracks have none, BPM stands in for it.
Tap a track to open the set with it.

Instead of a crate you can pick **All SoundCloud tracks** (or TIDAL, etc.): every stream
you've loaded in Serato that it has analyzed (BPM and key known). SoundCloud doesn't let
apps read your playlists, so Serato's history is the only list there is. **Set length**
then picks the tracks that flow best, 20 by default for streams, all tracks for a crate.
Serato doesn't keep streamed tracks in crates, so a SoundCloud set can't be saved as a
crate: **Copy track list** puts the running order on the clipboard instead. Saving a crate
that mixes files and streams keeps the files and says how many streams were left out.

Nothing in Serato changes unless you press **Save as new crate**. That only ever creates a
new crate file (`<crate> (set).crate`, or `... (set) 2` if the name is taken) next to your
other crates, and never opens an existing one for writing. Tracks on an external drive go
into a crate of the same name on that drive, which Serato shows as one crate. Restart
Serato to see it.

### Sets and the set builder

The **set builder** is a web page for planning a set on any device: your phone, a laptop,
or the DJ computer. SoundCloud doesn't let apps browse its catalog, so it works from the
tracks you've played in Serato. Add an opener, and the tracks that mix best after the last
one in the set are listed first, each with a match score. Between every pair it shows how
the transition works (key move, BPM change), drag or use the arrows to reorder, and
**Smooth order** reorders for the smoothest flow while keeping your opener.

- **On the DJ computer:** in Segue's **Sets** tab press **Open set builder**. It opens in
  your browser with your tracks already there, and every set you make shows up in the Sets
  tab straight away.
- **On another device:** use the Segue Sets page on claude.ai. Press **Get tracks file** in
  the Sets tab once (it saves `segue-tracks.json` to Downloads) and load that file on the
  page. Sets you make there are kept for your account on every device. When you're at the
  DJ computer, open the page and press **Send to Segue**: it saves a `.segue-set.json` file
  to Downloads, and Segue picks it up from there by itself. **Open a set file** in the Sets
  tab loads one from anywhere else.

Open a set in the **Sets** tab and press **Play**. Each track of the set you load onto a
deck is ticked off and the next one becomes **Up next**, shown in the Sets tab and as a
strip on the Live tab. Click a track (or the strip) to find it in Serato's search. Tracks
you'd already played before pressing Play don't count, jumping ahead skips the ones in
between, and the tick box marks a track played or not by hand. Sets live in a `sets`
folder next to the app.

**Add to Prepare** puts the set's unplayed tracks into Serato's Prepare panel, in order
(`ai_dj/prepare.py`). Segue searches Serato for each track, presses Serato's Ctrl+P, and only
does so when the selected search result is the right track, which it reads from Serato 4 and 5's
own database. It never writes to that database. Serato has to stay in front: clicking anywhere
else stops it.

### Gig recap

**More → Gig recap** shows a set you played, from Serato's history: how long it ran, how many
tracks, the BPM range and the tempo over the night, and how the mixes went (smooth, key change
or tempo jump). Each run of Serato with at least 3 tracks played counts as a gig. When Serato
closes after a gig, Segue offers its recap once.

- **Save as a set** puts the gig in the Sets tab, to play again or rework on the set builder.
- **Share card** saves a 1080×1920 picture (an Instagram story) with the stats, the tempo
  curve and the tracks to your Downloads folder.
- **Gig history** lists every past gig. Name one, like the venue, and the list says what you
  played where. Names are kept in `recaps/gigs.json` next to the app, which updates leave alone.

### Streamed tracks (SoundCloud, TIDAL, ...)

Streams have no file on disk and aren't in `database V2`. Serato still logs them in its
history with title and artist, plus BPM and key once it has analyzed them. Tracks from
TIDAL show up as `_54432030.tdl`, for example. The app uses that history in two ways:

- **Now playing:** a stream is detected like any other track. If it was only just loaded and
  Serato hasn't analyzed it yet, the app borrows its BPM and key from an earlier play.
- **Suggestions:** every stream you've played or loaded in any past set becomes a candidate,
  shown with a SoundCloud (or other service) badge.

Key and BPM must be known for a track to be suggested. Streams rarely carry energy or genre,
so those filters don't drop a track for missing them. The missing value counts as neutral in
the score instead.

Installs from before the rename (v0.1.0 and v0.2.0, in `%LOCALAPPDATA%\AI DJ`) move
themselves over when they update. Each one copies itself and its update key to the Segue folder,
swaps the "AI DJ" desktop shortcut for a "Segue" one and removes the old folder.

### Controller buttons

Settings → **Controller buttons** walks through setting up controls (Shift + browse knob, push, Load 1/2, Back on a DDJ; any control works) on the DJ controller for next suggestion,
previous suggestion and find in Serato (`ai_dj/controller.py`). Segue opens the controller's
MIDI input next to Serato, with the Windows MIDI calls, and only listens.

Two apps can only open one MIDI port together on Windows that has Windows MIDI Services
(rolling out to Windows 11 through Windows Update in 2026). Without it Serato keeps the port
and the settings card says so. To never take a controller away from Serato, Segue opens a
port only while Serato is running and has had 10 seconds to connect, doesn't retry a port
Serato holds, and closes everything when Serato closes. Nothing is opened until someone opens
the setup card. Learned buttons are in `segue-controller.json` in the install folder.

## Releasing a new version

Bump `__version__` in `ai_dj/__init__.py` (for example to `0.2.0`) and push it to `main`.
GitHub Actions sees a version that hasn't been released yet, runs the tests, builds `Segue-Setup.cmd` (the one file a release carries) and publishes
it as a release. The app installs that release the next time it opens. To build the
downloads locally instead, run `python3 tools/build_setup.py`.

## Known gaps

- **Only streams you've already loaded can be suggested.** SoundCloud doesn't let new apps
  search its catalog, so the app can't suggest a SoundCloud track you've never loaded in Serato.
  The TIDAL naming is confirmed from a real session file. SoundCloud is detected the same way,
  but its exact file naming still needs checking against one of your sessions.
- **Serato 4's library tables aren't documented.** Its history format is confirmed by
  another open-source tool (whats-now-playing), but the library fallback is a best guess
  until it has been tried against a real Serato 4 library.
- **Energy needs tags.** Without Mixed In Key (or hand-entered `Energy N` comments),
  the energy filter has nothing to work with. Adding audio analysis is a possible next step.
- **"Now playing" means the last track Serato marked as played.** Serato's history
  updates when a track counts as played, not the moment it's loaded. Picking a deck in the
  UI lets you base suggestions on the other deck.
- **Saved set crates haven't been opened in real Serato yet.** The new crate copies the
  header and columns of the crate it came from, so it should load like any other, but
  that needs checking on Serato DJ Pro 3.3.5. To see the set order there, sort the crate by
  its `#` column. Smart crates aren't read.

The session files in `tests/fixtures` come from the MIT-licensed
[whats-now-playing](https://github.com/whatsnowplaying/whats-now-playing) project, which
also documented the session field layout.
