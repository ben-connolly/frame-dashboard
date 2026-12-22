# Frame Dashboard

**A Home Assistant add-on repository that turns a Samsung Frame TV into a morning dashboard.**
It contains one add-on, **Frame Morning Summary**.

Each morning it wakes the TV and puts the day ahead on screen as a picture in Art Mode:
today's hour-by-hour weather, plus a week-ahead view of your calendars,
each in its own colour. During the day it quietly keeps the picture fresh, then gets out of the way.

<p align="center">
  <img src="docs/preview.jpg" alt="Frame Morning Summary dashboard on a Samsung Frame TV (sample data)" width="900">
</p>

[![Add this repository to Home Assistant](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2Fben-connolly%2Fframe-dashboard)

## Features

- **Wakes the TV on a schedule** and switches it to Art Mode with the new picture.
- **Today's conditions**: temperature, conditions and rainfall (mm) every two hours from
  7 am to 7 pm, from [Open-Meteo](https://open-meteo.com/) (no account or API key).
- **Week ahead**: today and the next six days, each with a forecast and its events.
  All-day events appear as boxed chips, timed events carry their time, and each calendar has its own
  colour. Days that are too full show a "+N more" note instead of clipping.
- **Google Calendar** support using each calendar's private iCal address, with up to five
  calendars, each in its own colour.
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

## Requirements and compatibility

- **Home Assistant OS or Supervised** (it is an add-on).
- **A Samsung Frame TV** on the same network as Home Assistant, with Art Mode.
- The Home Assistant **[Samsung Smart TV](https://www.home-assistant.io/integrations/samsungtv/)**
  integration, set up for the Frame. Its remote entity is how the add-on wakes the TV from
  standby.
- A calendar source that offers a private iCal (`.ics`) link, such as Google Calendar.

### Tested with

| | |
| --- | --- |
| TV | Samsung The Frame 50", **QA50LS03DAWXXY** (2024 model, LS03D series) |
| Home Assistant | Home Assistant OS on a Raspberry Pi 5 (aarch64) |
| Calendars | Google Calendar (private iCal addresses) |

This is the only TV it has been tested on. Other Frame models from the same era that support
Art Mode over the network should work, but older or newer firmware may behave differently:
menu names change between model years, and Samsung can change the local API without notice.
Reports from other models are welcome as issues.

## Installation

1. In Home Assistant open **Settings > Add-ons > Add-on Store**, then the three-dot menu
   and **Repositories**.
2. Add `https://github.com/ben-connolly/frame-dashboard` (or use the button above).
3. Find **Frame Morning Summary** in the store and install it.
4. Open its **Configuration** tab, enter your TV and calendars, then **Save** and **Start**.
   The first start may show an **Allow "FrameMorning"** prompt on the TV; accept it.

Full setup notes and every option are in the add-on's
[documentation](frame_morning/DOCS.md).

## Settings checklist

Menu names vary between Samsung model years. The paths below are for 2023 and later models;
on older ones the network settings are under **Settings > General > Network > Expert Settings**.

### On the TV

| Setting | Where | Value | Why |
| --- | --- | --- | --- |
| IP Remote | Settings > All Settings > Connection > Network > Expert Settings | **On** | Lets Home Assistant send remote keys and use the Art Mode API. |
| Power On with Mobile | Same page | **On** | Lets the TV be woken from standby over the network. |
| Autorun Last App | Settings > All Settings > General & Privacy > Start Screen Options | **On** | The TV resumes where it was left. The add-on leaves it in Art Mode, so it normally wakes straight back into Art Mode. |
| Start with Smart Hub Home | Same page | **Off** | The home screen plays audio from its preview tiles. Resuming the last app at least gives the TV a chance of waking into Art Mode. |
| Autorun Samsung TV Plus | Same page | **Off** | Stops it opening Samsung TV Plus, which blocks the Art Mode service. |
| Auto Power Off | Settings > All Settings > General & Privacy > Power and Energy Saving | **Off** (recommended) | Otherwise the TV can switch itself off with no remote input, so the picture disappears. |
| Sleep Timer and Off Timer | Settings > All Settings > General & Privacy > System Manager > Time | **Off** | Same reason. Use the add-on's own *Turn the TV off at* option for a bedtime. |
| Art Mode sleep options | In Art Mode, scroll to the bottom to *Art Mode Options* > Sleep Options | Set *Sleep After* to **Off** if you want the picture all day | Art Mode can otherwise switch the screen off after a set time or when the motion detector sees nobody. |

The Start Screen settings above are the combination used on the tested TV. If the TV was last
left in another app (a streaming app or the browser, say) it resumes that app instead, possibly
with sound. The add-on mutes the TV as it wakes, steps out of the app and moves it to Art Mode,
but it takes longer, so it is best to leave the TV in Art Mode at night.

The first time the add-on connects, the TV shows an **Allow "FrameMorning"** prompt. Accept it.

### On your network

- Give the TV a fixed address, either a static IP in its network settings or a DHCP
  reservation on your router, so the **TV IP address** in the add-on never goes stale.
- The TV and Home Assistant must be able to reach each other (same network or VLAN).
- If you can, connect the TV by Ethernet. Waking from standby is more reliable than over Wi-Fi.

### In Home Assistant

1. Set up the **Samsung Smart TV** integration and confirm it creates a `remote.` entity for the TV.
2. In the add-on's **Configuration** tab set the **TV IP address**, the **TV remote entity**, and
   your calendars. Everything else has a sensible default; see the
   [documentation](frame_morning/DOCS.md) for every option.
3. Your **home location** and **time zone** in Home Assistant (Settings > System > General) are
   used for the weather and the clock, unless you override them in the add-on.

### In Google Calendar

For each calendar open **Settings**, choose the calendar, then **Integrate calendar**, and copy
the **Secret address in iCal format**. Paste it into the add-on. Do not use the public address.

## How it works

1. At the morning time the add-on renders the picture from the weather and your calendars.
2. While the TV is still in standby, it uploads the picture over the TV's local Art Mode
   API, selects it and deletes the previous one, so only one image is ever kept on the TV.
   (If the TV won't accept it in standby, the upload happens after waking instead.)
3. It sends the power key through Home Assistant, mutes the TV and asks for Art Mode as it
   boots, so the TV comes up already showing the new picture.
4. It then watches for the TV to report Art Mode (for up to a configurable time) and restores
   sound as soon as it does. If it never does, it corrects Art Mode once and the TV stays muted.

Everything talks to the TV on your local network; the only outside requests are the weather
lookup and fetching your calendar feeds.

## Troubleshooting

| Symptom | What to check |
| --- | --- |
| The TV does not wake | Set **TV remote entity** to the Samsung remote entity (for example `remote.living_room_tv`). Confirm **Power On with Mobile** and **IP Remote** are on, and try Ethernet instead of Wi-Fi. |
| The TV wakes but shows an app | It resumed the app it was last left in. Leave the TV in Art Mode at night and check the **Start Screen Options** above. The add-on also tries to leave the app and retry; the log shows each step. |
| No picture appears | Open the add-on **Log** tab. Accept the "FrameMorning" prompt on the TV the first time. |
| Calendars are empty | Use the calendar's *Secret address in iCal format* (ends in `.ics`), not the public or embed link. |
| The TV switches itself off | Check **Auto Power Off**, the Sleep and Off timers, and the Art Mode *Sleep After* and motion detector settings in the checklist above. |
| The TV stays muted | The add-on leaves the TV muted if it cannot confirm Art Mode. Un-mute it with the remote once you are happy it is in Art Mode. |

## Privacy and security

No credentials or calendar links are stored in this repository. Calendar links live only in
the add-on's options inside Home Assistant, so treat them like passwords. The add-on needs
access to the Home Assistant API only to read your home location and to send the TV remote
command.

## Disclaimer

Frame Dashboard is an independent, unofficial project and is not affiliated with or endorsed
by Samsung, Google or Home Assistant. It uses the TV's local network API, which Samsung may
change in future firmware.
