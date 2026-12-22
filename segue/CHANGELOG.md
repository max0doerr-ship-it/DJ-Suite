# What's new in Segue

Each section becomes that version's release notes on GitHub, and the app shows it once after
updating. Write in plain words, one line per change, newest version first.

## 1.7.1

- **Settings are back inside DJ Suite:** the gear next to **More** opens them (it had gone missing in DJ Suite 0.5.1).
- **Simpler tabs:** **Add to Prepare** and its progress sit at the top of a set, next to **Play**. Deleting and starting over are behind **⋯**. In DJ Suite, Live shows about a quarter more tracks at once.
- **Add to Prepare is steadier:** it also works when the arrow keys have already moved Serato to the results, and one missed answer no longer looks like a failure.

## 1.7.0

- **Add to Prepare:** open a set in the **Sets** tab and press **Add to Prepare**. Segue puts its tracks into Serato's Prepare panel in order, SoundCloud tracks included, and tells you if any couldn't be found. It takes a few seconds per track and needs Serato in front, so do it before the gig; click anywhere else to stop. Tracks already in Prepare or already played are left out. Needs Serato DJ Pro 4 or newer.

## 1.6.4

- **Lighter on the laptop:** the green dot in the title bar breathes a few times when Segue starts watching Serato, then stays lit. Breathing for the whole gig kept the window redrawing 60 times a second; with Live open the window now uses about a tenth of the CPU it did.

## 1.6.3

- **The DJ Suite look:** Segue uses the same colors, text and rounded corners as the DJ Suite, fxbox and QueSet, so they feel like one app. Violet stays Segue's own color. Nothing about how it works changed.

## 1.6.2

- **Gig recap opens straight away:** with a long history it took several seconds (about 6 seconds with 200 saved sets and 20,000 tracks, now under a tenth of a second). Recap and Stats are now worked out once and kept until Serato saves something new.
- **Mashups 3x quicker** on a big library, and Segue does less work every 2 seconds while it watches Serato.
- **Fixed:** the first-run guide showed an orange SoundCloud dot that tracks no longer have. It now explains the grey dot (a file on this computer).
- **Fixed:** the green dot in the title bar went grey on the Sets, Stats and Recap tabs even though Segue was fine.
- **Stats fits a narrow panel:** the key wheel and its list no longer squash each other when Segue is docked small.

## 1.6.1

- **DJ Suite:** Segue rests while you're on another tab, so it uses less of the computer, and shows as a wider, easier-to-read column. Ctrl+1 to Ctrl+4 switch tabs from inside Segue too.

## 1.6.0

- **Fixed: Segue could stop fxbox.** Both apps used the same spot on your computer (port 8765), so opening Segue, or closing Serato, could switch off fxbox's effects mid-set. Segue moved to its own port (8766) and only ever closes another Segue.
- **Works inside the DJ Suite:** Segue can show as the Live and Sets tabs of one window with fxbox. Find and the 1 / 2 load buttons work there too.

## 1.5.2

- **Controller buttons, redesigned:** the card names your controls ("Shift + turn browse knob") and says what each does, and the line lights up when you press it. **Set up** walks you through one control at a time: hold Shift and turn the browse knob, push it, press Load. **Change** redoes just one line, and **Turn off** stops Segue listening.
- **Controller buttons:** Shift + Load on deck 1 or 2 loads the highlighted suggestion onto that deck.

## 1.5.1

- Fixed: in a small or docked Segue, the What's new card after an update could run below the window, so you couldn't reach Got it. The card now always fits, has a close button at the top, and Esc closes it too.
- **Fixed:** the **1** and **2** load buttons did nothing in Serato. Segue now presses the arrow keys the way a real keyboard does, so Serato recognises its load shortcut.
- **Controller buttons:** Segue listens to your controller the same way Serato does, so it can hear it with Serato DJ Pro 5 on Windows' new MIDI system. Segue's log now also says whether it can hear the controller.

## 1.5.0

- **Load with one click:** SoundCloud suggestions have **1** and **2** buttons. Segue searches Serato for the track and loads the top result onto that deck. Turn on **Protect playing deck** in Serato's settings so a deck that's playing can never be swapped by mistake.
- Tracks no longer each carry an orange SoundCloud dot. Almost all of them are SoundCloud, so it was just noise. A track that's a file on your computer gets a small grey mark instead.
- When you load a new track, the suggestions fade over in one smooth go instead of popping in one by one.
- **Works with Serato DJ Pro 5:** Serato 5 keeps your play history and SoundCloud tracks in a new place, so smarter picks, Stats, gig recaps and the set builder's track list read them from there now.
- Smarter picks: Segue now learns which tracks go together in your sets, what goes with what you've played tonight and what's in your recent sets, and ranks those first. Replaying your own sets, the track you actually played next now shows up in the top suggestions about three times as often.
- Key counts for less when your sets show you don't mix in key much, and tracks you've mixed together before are no longer hidden by the tempo filter.
- A stream Serato hasn't analysed yet now gets suggestions straight away if you've played it before, instead of "Serato hasn't analysed this one yet".
- SoundCloud names are easier to read: "Drake - Which One (Hills Remix) [FREE DOWNLOAD]" by HILLS HOUSE MIXES now shows as **Which One (Hills Remix)** by **Drake**, so a small or docked Segue shows the song instead of cutting it off after the artist. Hover a track for its full SoundCloud name. Finding it in Serato still searches the full name.
- Docked, a track whose name fills the row no longer shows a stray first letter of the artist after it.
- Finding a track in Serato leaves out "FREE DL" and "*Free Download*" in a name too, and a very long name is cut between words, not halfway through one, so Serato's search finds more of them.
- Segue keeps its log when it opens by itself with Serato. Before, only a Segue you opened by hand kept one, which made problems at a gig hard to look into.

## 1.4.0

- Resize Segue by dragging any edge or corner, also while it's docked in the bottom-right. It remembers the size you pick.
- Docked, Segue looks like part of Serato: the playing track and filters take one line each, so the list shows about three times as many tracks. Dragged wider, it splits into two columns. It lines up with Serato's own window, so it reaches the bottom of the screen when Serato is full screen.
- New strip look: press Ctrl+Alt+Space and Segue turns into one line in the empty bar along the bottom of Serato, with the next tracks side by side. Ctrl+Alt+Left and Right pick a track, Ctrl+Alt+Enter finds it in Serato, and Ctrl+Alt+Space puts Segue back in the corner, so one key swaps between the corner and the bar. These keys work while Serato has the keyboard, and the arrows and Enter only while the strip shows.
- The strip sits in the same row as Serato's Autoplay button, right next to it. Turn on "Strip covers Autoplay" in settings and it uses the whole bar instead.
- The dock button glides Segue into the corner and, pressed again, back to where it was, and it remembers the size you gave it while docked.
- Segue's log no longer fills up with harmless "connection aborted" errors when the panel stops waiting for an answer, so a real problem is easier to spot.
- Fixed: in a small or docked Segue, the Controller buttons page could not be closed, because its Done button sat below the window. It now has a close button at the top, and Esc or a click outside it closes it too.

## 1.3.0

- **Fits over Serato:** Segue now looks like part of Serato: always dark, flat and square, with tighter rows, so you see about twice as many suggestions in the same space. The list fades out at the bottom instead of cutting a track in half.
- **Dock:** the new corner button next to fold snaps Segue into the bottom-right of your screen, sized to Serato's track list. The first time Segue opens, it starts there. Docked and folded, it's just a bar along the bottom.
- **Opens and closes with Serato:** open Serato and Segue opens by itself, without taking the keyboard from Serato. Close Serato and Segue closes too, after giving you a minute to open your gig recap. Open Segue once after updating to turn this on, and turn it off in settings with **Open with Serato**.
- **Fold while mixing:** when you leave Segue alone for a while, it quietly fades down to its slim bar, and opens again when you load a new track. It never folds while your mouse is on it or right after you load a track, and if you fold it yourself it stays folded. You can turn this off in settings.
- **See-through:** a slider in settings lets Serato show through Segue. Press **Keep** to keep the new level; otherwise Segue goes back to solid after a few seconds. **Ctrl+Alt+S** makes it solid any time, and Segue always opens solid.
- **Up next:** click the star on a suggestion to keep it in a short Up next list above the suggestions, so it doesn't get lost when the list changes. It drops off by itself once you load it. The star shows faintly on every suggestion, so you don't have to hover to find it.
- **Sets:** a simpler start. **Plan a set** and **Use on your phone** are up front, and opening a set file or getting a tracks file sit under **Other ways**.
- **Set builder on your phone:** in the Sets tab, press **Use on your phone**, then **Turn on**, and scan the code with your phone's camera. Your phone stays paired and gets the same live set builder over your home Wi-Fi, with your tracks, covers and waveforms, and sets you save there go straight into Segue. The first time, Windows asks whether Segue can use the network: make sure **Private networks** is ticked and press **Allow access**.
- **Settings** has its own gear button in the title bar on every tab, and opens over the list instead of pushing it down. **Controller buttons** lives there now, and the More menu keeps just Mashups, Set prep, Stats and Gig recap.
- **Controller buttons:** knobs work too. Hold **Shift** and turn the browse knob one click right for next or one click left for previous.
- **Controller buttons:** a new button clears Serato's search box, ready for the next search.
- **Gig recap:** under **More**, see your last set in numbers: how long you played, how many tracks, your BPM range and tempo over the night, and how many mixes were smooth, changed key or jumped in tempo. When you close Serato after a gig, Segue offers the recap.
- **Gig recap:** **Save as a set** puts the gig in the Sets tab, and **Share card** saves a picture of it for an Instagram story to your Downloads.
- **Gig history:** every past gig in one list. Give one a name, like the venue, to remember what you played where.
- **Energy** and **Genre** filters hide themselves while your tracks don't have those tags. SoundCloud tracks never do, so the buttons did nothing for you. They come back once a few tracks have the tag, or when the track you load has it.
- The **Style** filter is now called **My style**.
- Messages like "Searching Serato for it" now pop up over the bottom of Segue, where you'll see them.
- **Controller buttons:** moving a fader or EQ knob no longer counts as holding Shift, a normal knob goes the way you turn it, and a damaged settings file no longer stops every button.
- Pulling out a USB drive with Serato music on it no longer stops Segue updating, and a drive plugged in while Segue is open is picked up.
- A set you delete no longer comes back from its old file in Downloads. Set files are found even if Downloads is on another drive or in OneDrive.
- An update that can't finish (say, a file held open by the virus scanner) no longer gets stuck retrying on every start, and Segue tells you when an update didn't install.
- Folding Segue to its bar and back no longer shrinks it each time on screens scaled above 100%.

## 1.2.0

- **Controller buttons** now has its own place in the **More** menu, so changing which button does what is one click away.
- **Controller buttons:** hold **Shift** while you press a button to set Shift + that button, so your normal Serato buttons keep doing what they do.
- **Sets:** a track's preview now opens right under it in the set builder, with its waveform, instead of in a bar along the bottom of the page. **Hear it** opens under the transition the same way.

## 1.1.0

- **Controller buttons:** set buttons on your DJ controller to move through Segue's suggestions and find the highlighted one in Serato. Open settings, then **Controller buttons**. It needs a Windows 11 update that lets Serato and Segue share the controller; Segue tells you if your PC doesn't have it yet.
- **Segue is lighter on your laptop.** While it sits there watching Serato it now does almost no work: the green live dot used to make the panel redraw itself 60 times a second, and suggestions were worked out from scratch every 2 seconds even when nothing had changed.
- Suggestions show up quicker after you load a track, and Segue opens faster.
- **Set prep** builds a set faster, and trying another shape, length or first track is quicker still. Going back to a set you just built is instant.

## 1.0.0

- **Set builder:** preview any SoundCloud track right in the page, with Serato's waveform, your cue points and the drops marked. Click the waveform to jump there.
- **Set builder:** press **Build for me**, pick a length and a shape (warm up, build, peak time or steady), and it fills your set with tracks that mix well, keeping any you already added.
- **Set builder:** press **Hear it** between two tracks to hear one run into the next. It isn't beatmatched; it's for checking that the change of vibe works.
- **Set builder:** see each track's length, cover and play count, when it starts in the set and how long the whole set runs. Sort by **Least played** to find tracks you haven't worn out.
- **More SoundCloud tracks get a key and BPM**, because Segue now reads the analysis Serato saves for each stream. A track you just loaded picks them up a moment later.
- Fewer tabs: **Live** and **Sets** are up front, and Mashups, Set prep and Stats are under **More**.
- Segue opens where you left it, at the same size. The new arrow next to minimise folds it down to its title bar, which still shows the best next track.
- Right-click any track to copy its name, for when Serato's search doesn't find it.
- The **Key** filter now starts off, since most real mixes cross keys. Tracks in a matching key still rank higher.
- When nothing matches, **Show more tracks** loosens the filters in one click. Hover over a filter to see what it does.
- A short **How Segue works** card shows once. Bring it back from settings any time.
- **Larger text:** a new switch in settings makes everything a bit bigger.
- Small animations when a new track loads, a tab changes or you click a track. They're turned off if Windows is set to reduce animations.
- Stats count each play once. Serato logs many SoundCloud plays more than once, which doubled the numbers.
- SoundCloud tracks in Serato's library are no longer mistaken for local files, so Stats no longer lists thousands of them as unplayed.
- The Style score no longer learns clashing keys or big tempo jumps as your usual move.
- Long track names are no longer cut off. Streamed tracks get a small orange dot instead of a label, the filter buttons wrap in a narrow panel, and an empty strip under the playing track is gone.
- If Segue crashes, the log from that run is kept as segue-previous.log, so the cause can be found.
- Spotify tracks in your history are labelled Spotify instead of "Streaming".
- A long **What's new** list now scrolls inside its card, so **Got it** stays on screen.

## 0.10.0

- Fixed the close and minimise buttons, which did nothing. Minimise now sends Segue to the taskbar.
- Dragging the panel around is smooth now, like any other window.
- Resize the panel by dragging either bottom corner.
- **Sets:** plan a set on the new set builder page, on your phone or any computer, from the SoundCloud tracks you've played. It lists what mixes best after your last track and shows how each transition works. Open the set in Segue's new Sets tab, press Play, and Segue shows what's up next, ticks tracks off as you load them, and finds the next one in Serato's search with one click.

## 0.9.2

- Segue now opens like a normal app: it has its own icon in the taskbar, an entry in the Start menu, and no black window when it starts. Right-click it in the taskbar and choose **Pin to taskbar** to start it with one click.

## 0.9.1

- Fixed the setup file stopping with "Segue couldn't be unpacked" on PCs that never had the old AI DJ app. If setup ever fails now, it says why and saves the details to Segue-setup.log.

## 0.9.0

- Segue now stays on top of Serato, even when Serato is full screen or you click into it.
- **Mashups:** a new tab that finds tracks to play on top of the one you just loaded, like an acapella over an instrumental. It reads "Acapella", "Instrumental", "Dub" or "Tool" from track names, needs keys and tempo to sit close, and tells you when Serato's key shift fixes a near miss (for example "key shift −1").
- Fixed dragging a suggestion onto a deck, which didn't start from the suggestion list.
- **Stats:** a new tab that shows the keys, tempos and genres you actually play, your most played tracks, favourites you haven't played lately, and gaps in your library, like a key next to your favourite one where you own few tracks. Switch between all time, the last 3 months and your last set.
- Click a streamed SoundCloud or TIDAL suggestion and Segue switches to Serato and puts its name in Serato's search, so you can drag it onto a deck from there. Serato's streaming search button needs to be on for SoundCloud results to show.
- Clicking or dragging a suggestion no longer sometimes does nothing. The list used to be redrawn every 2 seconds, which could swallow a click that landed at that moment.
- When Serato hasn't analysed the track you just loaded (no key or BPM yet, common with new SoundCloud tracks), Segue now says so instead of showing a list of 0% matches.
- Opening Segue while it's already running, or running the setup again, now replaces the open copy instead of leaving two Segues that answer at random.
- Fixed updates on PCs where the Windows user folder has a space in its name, and made the update download safer with a private update key.
- Segue keeps working if it can't read Serato's history file for a moment while Serato is writing it, and a leftover Serato 4 library no longer hides what Serato 3 is playing.
- Faster suggestions for big libraries.

## 0.8.1

- Fixed the setup file, which stopped with "Segue couldn't be unpacked" on Windows.
- Each release is now just one download, Segue-Setup.cmd. If you installed an earlier version, run this setup file once.

## 0.8.0

- Drag a suggestion straight from Segue onto a Serato deck or crate, just like dragging a file from Explorer. Streamed tracks can't be dragged; find those in Serato's streaming browser.
- A song you've already played is left out of suggestions for the rest of that Serato session (it comes back next time), even if you played it from SoundCloud and also have it as a file. The song on your other deck isn't suggested either.
- **Set prep from SoundCloud:** pick "All SoundCloud tracks" instead of a crate to build a set from every SoundCloud track you've played in Serato. Since Serato can't keep those in a crate, **Copy track list** gives you the running order instead.
- **Set length:** choose how many tracks the set should have, and Segue picks the ones that flow best.

## 0.7.0

- Every version now has notes like these, on GitHub and in the app.
- After Segue updates itself, a "What's new" card shows what changed. Tap **Got it** to hide it.

## 0.6.0

- Suggestions now follow the last track you drag onto either deck, as soon as it's loaded. You don't have to press play first.
- The Last played / Deck 1 / Deck 2 buttons are gone, since you no longer need them.

## 0.5.0

- New look: a Segue title bar with minimise and close, a violet accent, key tags and a colour stripe on each track.
- The match score is now a number with a bar.
- Set prep notes treat half and double time properly. A 62 BPM track after a 124 BPM one reads "half time", not "-62 BPM".

## 0.4.0

- **Set prep:** pick a crate and Segue puts it in an order that flows, with an energy arc (peak, build or flow). You can save the result as a new crate. Your existing crates are never changed.
- New flat app icon.

## 0.3.0

- The app is now called **Segue**. Earlier "AI DJ" installs move over by themselves the next time they update, shortcut included.

## 0.2.0

- New app icon on the desktop shortcut.
- Cleaner panel: darker in dark mode, bigger track names and BPM, key colours on the Now Playing card, and energy bars coloured by level.
- Updates can work without a key if the GitHub repo is ever made public.

## 0.1.0

- First release. A small panel floats over Serato DJ Pro and suggests tracks that mix well with the one you're playing.
- Matches on key (Camelot), BPM (including half and double time), energy and genre. Each one can be switched on or off.
- Learns your style from your past sets, and recognises SoundCloud and other streamed tracks.
- Updates itself from GitHub.
