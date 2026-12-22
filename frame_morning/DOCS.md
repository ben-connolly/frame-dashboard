# Frame Morning Summary

Wakes your Samsung Frame TV each morning and shows the day ahead as a picture in Art Mode:
today's conditions, and the week ahead from your calendars. Through the day it quietly keeps
the picture fresh.

## Before you start

Menu names vary between Samsung model years. On older models the network settings are under
**Settings > General > Network > Expert Settings**.

**On the TV**

- **IP Remote**: On. *(Settings > All Settings > Connection > Network > Expert Settings)*
- **Power On with Mobile**: On. *(same page)*
- **Start Screen Options** *(Settings > All Settings > General & Privacy)*: turn **Autorun Last
  App** on and **Start with Smart Hub Home** and **Autorun Samsung TV Plus** off. This is the
  combination used on the tested TV. The Smart Hub Home screen plays audio from its preview
  tiles, whereas resuming the last app can wake the TV straight back into Art Mode, because the
  add-on leaves it there. If the TV was last left in another app it resumes that app, and the
  add-on has to step out of it, which takes longer. Leave the TV in Art Mode at night.
- **Auto Power Off**, **Sleep Timer** and **Off Timer**: Off, otherwise the TV can switch itself
  off and the picture disappears. Use *Turn the TV off at* below for a bedtime.
- **Art Mode sleep options** *(in Art Mode, scroll to the bottom)*: set *Sleep After* to Off if you
  want the picture all day.

**On your network**

- Give the TV a fixed IP address (static, or a DHCP reservation on your router).
- Use Ethernet if you can; waking from standby is more reliable than over Wi-Fi.

**In Home Assistant**

- Set up the **Samsung Smart TV** integration so the TV has a `remote.` entity.
- Check your home location and time zone in Settings > System > General.

Tested on a Samsung The Frame 50" (QA50LS03DAWXXY, 2024) with Home Assistant OS on a
Raspberry Pi 5.

## Setup

1. Open the **Configuration** tab and fill in:
   - **TV IP address** (required).
   - **TV remote entity**: the Samsung remote entity Home Assistant already has for the TV
     (for example `remote.living_room_tv`). This is the most reliable way to wake the TV
     from standby.
   - **Calendars**: one entry per Google Calendar. Use each calendar's **Secret address in
     iCal format** (Google Calendar > Settings > the calendar > Integrate calendar). It ends
     in `.ics`. Treat it like a password.
   - Your name, and any schedule settings you want to change.
2. Press **Save**, then **Start**.
3. Open the **Log** tab. With *Update when the add-on starts* on, you should see the picture
   rendered and uploaded within a minute, provided the TV is on and in Art Mode.
4. The first time, the TV may ask you to allow "FrameMorning". Accept it.

Weather comes from Open-Meteo. Location and time zone default to your Home Assistant home
settings, so you usually do not need to fill those in.

## Options

| Option | Default | What it does |
| --- | --- | --- |
| Your name | empty | Used in the greeting, for example "Good morning, Alex". |
| Location name, latitude, longitude, time zone | Home Assistant's | Only needed to override Home Assistant's home settings. |
| TV IP address | required | The Frame's address on your network. |
| TV remote entity | empty | Samsung remote entity used to send the power key. |
| TV MAC address | empty | Optional extra wake-up method (Wake on LAN). |
| Wake in the morning | on | Turns the morning wake-up on or off. |
| Morning time | 06:25 | When the TV is woken and the picture is shown. |
| Refresh during the day | on | Keeps the picture current. |
| Refresh from / to | 07:00 / 21:00 | The window in which refreshes happen. |
| Refresh every (minutes) | 60 | Refresh interval, from 10 to 720. |
| Turn the TV off at | empty | Optional bedtime; sends the power key if the TV is on. |
| Update when the add-on starts | on | Renders and uploads a picture on start-up. |
| Art Mode check time (seconds) | 25 | After waking, checks every few seconds for up to this long that the TV is in Art Mode and unmutes as soon as it is. If it never is, corrects it once. Set 0 to skip. |
| Mute while waking | on | Mutes the TV as it wakes so a resuming app cannot make sound. |
| Restore sound after waking | on | Puts the mute setting back once Art Mode is confirmed. |
| Calendars | none | Up to 5. Name and secret iCal address for each calendar. |

### Calendar colours

Each calendar (up to five; extras are ignored) gets its own colour, chosen in the control
panel's colour section next to the other colours, with a live preview. All-day events appear
as chips tinted in that colour, and timed events show their time in it. Colours follow the
calendar's position in the list.

## What it does

- **Morning**: if the TV is in standby the new picture is uploaded first, then the TV is
  switched on and muted, so it wakes already showing it (if the upload is refused in
  standby, it is uploaded after waking instead). If the TV comes up in an app, the add-on steps out of it and retries.
  Sound is restored only once Art Mode is confirmed; if it cannot be confirmed the TV is left
  muted and the log says so.
- **Refresh**: updates the picture only if the TV is already on and showing Art Mode. It
  never wakes the TV and never interrupts normal viewing.
- **Housekeeping**: only the most recent summary picture is kept on the TV; older ones are
  deleted.

Every request to the TV has a time limit, so a TV that stops answering cannot hang the
add-on.

## Control panel

Open **Frame Morning** from the Home Assistant sidebar to:

- **Preview** the picture without touching the TV.
- **Refresh now**, or **Wake TV and show now**.
- **Test: upload while TV is in standby** (switch the TV off first) to check the early upload works on your TV.
- Adjust the **colours** with pickers and a live preview, then save, or reset to defaults.
- See the current picture and the latest log lines.

## Troubleshooting

- **The TV does not wake**: check the TV remote entity name, and that *IP Remote* and *Power
  on with Mobile* are on.
- **The TV wakes into an app**: it resumed the app it was last left in. Leave the TV in Art Mode
  at night, check the Start Screen settings above, and look at the Log tab to see what the
  add-on did.
- **Calendars are empty**: use the secret iCal address (ends in `.ics`), not the public or
  embed link.
- **The TV stays muted**: Art Mode could not be confirmed. Un-mute with the remote.

Calendar links are stored in the add-on's options and are never written to the log.
