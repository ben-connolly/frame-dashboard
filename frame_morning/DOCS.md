# Frame Morning Summary

Wakes your Samsung Frame TV each morning and shows the day ahead as a picture in
Art Mode: the weather, today's calendar, and the next 7 days. Through the day it
quietly keeps the picture fresh.

## Before you start (on the TV)

In the TV's network settings turn on **IP Remote** and **Power on with Mobile**.

## Setup

1. Open the **Configuration** tab and fill in:
   - **TV IP address** (required).
   - **TV remote entity**: the Samsung remote entity Home Assistant already has for
     the TV (for example `remote.50_the_frame`). This is the most reliable way to
     wake the TV from standby.
   - **Calendars**: one entry per Google Calendar. Use each calendar's
     **Secret address in iCal format** (Google Calendar, Settings, pick the
     calendar, Integrate calendar). It ends in `.ics`. Treat it like a password.
   - Your name, plus the morning time and refresh settings if you want to change them.
2. Press **Save**, then **Start**.
3. Open the **Log** tab. With "Update when the add-on starts" on, you should see the
   picture rendered and uploaded within a minute (provided the TV is on and in Art Mode).
4. The first time, the TV may ask you to allow "FrameMorning". Accept it.

Weather uses Open-Meteo. Location and time zone default to your Home Assistant
home settings, so you usually don't need to fill those in.

## What it does

- **Morning time** (default 06:25): if the TV is in standby it is switched on, the
  summary is uploaded and Art Mode is turned on. The picture is up about a minute later.
- **Refresh** (default every 60 minutes, 07:00 to 21:00): updates the picture only if
  the TV is already on and showing Art Mode. It never wakes the TV and never
  interrupts normal TV.
- **Art Mode check delay** (default 25 seconds): after waking the TV, the add-on waits this long, checks once that the TV is in Art Mode, and corrects it once if not. Set 0 to skip the check. It never checks again afterwards.
- **Mute while waking** (default on): mutes the TV as soon as it wakes so a resumed app cannot make sound, then restores your previous mute setting once Art Mode is confirmed. If Art Mode is not confirmed the TV is left muted, and the log says so. It cannot cover the first second or so before the TV accepts the command.
- **Restore sound after waking** (default off): by default the TV is left muted after the morning routine so no mute icon flashes in Art Mode; un-mute it with the remote when you next watch something. Turn this on to put your previous mute setting back once Art Mode is confirmed.
- **Turn the TV off at** (optional): sends the power key at that time if the TV is on.

## Notes

- Only the Frame's most recent summary picture is kept on the TV; older ones are deleted.
- If the morning wake does not work, check the TV remote entity name in the
  Configuration tab and look at the Log tab.
- Calendar links are stored in the add-on's options. They are not written to the log.
