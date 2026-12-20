# Frame Morning

**A Home Assistant add-on that turns a Samsung Frame TV into a morning dashboard.**

Each morning it wakes the TV and puts the day ahead on screen as a picture in Art Mode:
today's hour-by-hour weather, plus a week-ahead view of your calendars with birthdays
picked out. During the day it quietly keeps the picture fresh, then gets out of the way.

<p align="center">
  <img src="docs/preview.jpg" alt="Frame Morning dashboard on a Samsung Frame TV (sample data)" width="900">
</p>

[![Add this repository to Home Assistant](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2Fben-connolly%2Fframe-dashboard)

## Features

- **Wakes the TV on a schedule** and switches it to Art Mode with the new picture.
- **Today's conditions**: temperature, conditions and rainfall (mm) every two hours from
  7 am to 7 pm, from [Open-Meteo](https://open-meteo.com/) (no account or API key).
- **Week ahead**: today and the next six days, each with a forecast and its events.
  All-day events appear as boxed chips, timed events carry their time, and birthdays are
  highlighted. Days that are too full show a "+N more" note instead of clipping.
- **Google Calendar** support using each calendar's private iCal address, with any number
  of calendars.
- **Hourly refresh** (configurable) that only updates the picture when the TV is already
  on and showing Art Mode. It never wakes the TV and never interrupts normal viewing.
- **Sound safe**: mutes the TV as it wakes so an app resuming cannot make noise, and only
  restores sound once Art Mode is confirmed.
- **Resilient**: every TV call has a time limit, so an unresponsive TV cannot hang the
  add-on. If the TV wakes into an app, the add-on steps out of it and retries.
- **Control panel** in the Home Assistant sidebar: preview the picture without touching the
  TV, refresh now, wake the TV and show it now, and tune the colours with a live preview.
- **Private**: runs entirely on your Home Assistant. Calendar links never leave it and are
  not written to the log.

## Requirements

- Home Assistant OS or Supervised (it is an add-on).
- A Samsung Frame TV on your network. Developed and tested on a recent 50" Frame; other
  Frame models that support Art Mode over the network should work.
- On the TV, in its network settings, turn on **IP Remote** and **Power on with Mobile**.
- The Home Assistant [Samsung Smart TV](https://www.home-assistant.io/integrations/samsungtv/)
  integration is recommended. Its remote entity is the most reliable way to wake the TV
  from standby.

## Installation

1. In Home Assistant open **Settings > Add-ons > Add-on Store**, then the three-dot menu
   and **Repositories**.
2. Add `https://github.com/ben-connolly/frame-dashboard` (or use the button above).
3. Find **Frame Morning Summary** in the store and install it.
4. Open its **Configuration** tab, enter your TV and calendars, then **Save** and **Start**.
   The first start may show an **Allow "FrameMorning"** prompt on the TV; accept it.

Full setup notes and every option are in the add-on's
[documentation](frame_morning/DOCS.md).

## Recommended TV settings

The Frame cannot be told to start in Art Mode, so after waking it can resume whatever app
it was last using. Under **Settings > General & Privacy > Start Screen Options** (the exact
names vary by model):

| Option | Setting |
| --- | --- |
| Start with Smart Hub Home | On |
| Autorun Last App | Off |
| Autorun Samsung TV Plus | Off |

With these set the TV wakes into a quiet home screen, and the add-on moves it into Art Mode.

## How it works

1. At the morning time the add-on renders the picture from the weather and your calendars.
2. If the TV is in standby, it sends the power key through Home Assistant, mutes the TV and
   asks for Art Mode as it boots.
3. It uploads the picture over the TV's local Art Mode API, selects it and deletes the
   previous one, so only one image is ever kept on the TV.
4. After a short settle delay it checks once that the TV is in Art Mode and corrects it
   once if not, then restores sound.

Everything talks to the TV on your local network; the only outside requests are the weather
lookup and fetching your calendar feeds.

## Troubleshooting

| Symptom | What to check |
| --- | --- |
| The TV does not wake | Set **TV remote entity** to the Samsung remote entity (for example `remote.living_room_tv`). Confirm **Power on with Mobile** and **IP Remote** are on. |
| The TV wakes but shows an app | Apply the **Recommended TV settings** above. The add-on will also try to leave the app and retry; the log shows each step. |
| No picture appears | Open the add-on **Log** tab. Accept the "FrameMorning" prompt on the TV the first time. |
| Calendars are empty | Use the calendar's *Secret address in iCal format* (ends in `.ics`), not the public or embed link. |
| The TV stays muted | The add-on leaves the TV muted if it cannot confirm Art Mode. Un-mute it with the remote once you are happy it is in Art Mode. |

## Privacy and security

No credentials or calendar links are stored in this repository. Calendar links live only in
the add-on's options inside Home Assistant, so treat them like passwords. The add-on needs
access to the Home Assistant API only to read your home location and to send the TV remote
command.

## Disclaimer

Frame Morning is an independent, unofficial project and is not affiliated with or endorsed
by Samsung, Google or Home Assistant. It uses the TV's local network API, which Samsung may
change in future firmware.
