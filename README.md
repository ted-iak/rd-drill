# RD Drill Deck

Training tools for FPV race directors to practise with **FPVTrackside** without real pilots.

**Open the drill deck on your phone: https://ted-iak.github.io/rd-drill/**

- **`index.html`** is a mobile drill deck. It has 28 scenario cards across five categories: timing faults, race control, exits and entries, quads and channels, and field conditions. Each card has the situation, an operator script, what the race director should do, and a debrief. It is one self-contained page; open it in any browser or host it with GitHub Pages. The *Sim setup* tab explains how to run practice races with no pilots.
- **`solo_operator.py`** is an automated race operator for FPVTrackside's **Dummy** timer, for solo practice. It is a single Python file that needs only the standard library.
  - **Heat mode:** it fires the Dummy timer's Alt+Numpad keys to simulate pilots lapping and hides one fault in each heat (ghost lap, missed lap, crash, a lane missing laps, timer blackout, crossed lanes). After the heat it says what happened and grades your corrections.
  - **`--setup-drill`:** it gives you a race-day brief with Novice and Pro classes, a channel set and a pack limit. You build the event by hand in FPVTrackside, and the script reads it back and grades it.
  - **`--check`:** it checks that everything is set up.

> Status: early testing. The debriefs follow general MultiGP-style practice and are not rulebook citations. Check your chapter's current rules.

## Requirements

- Windows, with FPVTrackside installed. Key presses only work on Windows; `--check`, `--setup-drill` and `--dry-run` run anywhere.
- Python 3.8 or newer.
- In FPVTrackside:
  - Timing settings → **Add** → **Dummy**. Leave "Generate random laps" **off** and keyboard shortcuts **on** (the default).
  - Settings → Web → **Auto start HTTP Server**, then restart FPVTrackside. Open `http://localhost:8080/api/v1/docs` to confirm the API console loads. Builds without the API can use `--no-api`, which has no auto-detection and no grading.

## Quick start

```
python solo_operator.py --check          # is everything ready?
python solo_operator.py --test-keys      # start a race, click into FPVTrackside: one lap should appear
python solo_operator.py --level 1        # fly heats with hidden faults (levels 1-3)
python solo_operator.py --setup-drill    # race-day build drill
python solo_operator.py --regrade        # grade the saved brief again
python solo_operator.py --no-api --pilots 4 --laps 3   # FPVTrackside builds without the web API
```

Keep the FPVTrackside window in front during a heat. The script only sends key presses while it is in front, and it skips them otherwise. Windows types special characters for Alt+Numpad combinations, so keep the cursor out of text fields during a heat.

## How it works

- **Laps come from key presses, not the API.** Laps added through FPVTrackside's REST API are stamped "Manual", which would give the fault away. Alt+Numpad presses produce ordinary Dummy timer crossings. Numpad 0 is the first frequency the timer listens on, Numpad 1 the second, and so on (from `Timing/DummyTimingSystem.cs` in FPVTracksideCore).
- **The API is used read-only:** race state (`/race-control`), the event (`/event`, `/meeting`) and crossings (`/races/{id}/detections`), for detecting races and grading.

## Testing status

| Part | Status |
|---|---|
| `--test-keys`, heat mode with `--no-api` | Works on a real FPVTrackside install |
| API connection | Docs console loads on a real install |
| Grading after heats, `--setup-drill` grading, `--check` | Tested against a simulated API built from FPVTrackside's source; not yet against a real install |

Please report what works and what doesn't. Include the script's output, and your FPVTrackside version.

## Not affiliated

This is an independent tool. It is not made or endorsed by FPVTrackside or MultiGP.

## License

MIT. See [LICENSE](LICENSE).
