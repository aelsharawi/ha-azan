# Changelog

## 0.5.2

- After a restart, a pending dua no longer plays for a disabled prayer. Speaker volumes are still restored.

## 0.5.1

- Added a **Test Friday azan** button that plays your Friday recording on any day. Without a Friday recording, it plays the Dhuhr azan, as Friday would.

## 0.5.0

- Added **Configure → Jumu'ah (Friday) azan and reminder**: choose a separate azan for Friday Dhuhr and an extra, earlier reminder, for example 30 minutes before. The regular Dhuhr reminder still plays. Both are off until you set them.

## 0.4.3

- Improved Echo address checks and added a repeatable speaker test and dashboard card to the configuration menu.
- Corrected prayer dates across the international date line and skipped-midnight daylight saving transitions. Omit Asr when the sun stays below the horizon.
- Restored missed reminders in notifications-only mode, with a countdown to prayer time. Expired reminders no longer wait for offline speakers.
- Skip the follow-up dua on a media player that never reports playback or times out.
- Kept voice downloads working on Home Assistant versions without percentage progress updates.
- Added a diagnostics download with aggregate schedule and playback status.

## 0.4.2

- The setup wizard now pre-selects any speaker that can play media, including Bluetooth speakers exposed through Music Assistant, MPD or Squeezelite.
- Added a one-minute setup video, linked from the README and from the wizard’s first step.

## 0.4.1

- Added the Azan icon (`custom_components/azan/brand/`), shown in Home Assistant 2026.3 and later and in HACS.
- The HACS validation now runs with every check enabled, as required for the HACS default store.

## 0.4.0

- Added guided setup with suggested prayer calculations, today’s timetable, speaker discovery, and an optional playback test.
- Added consent-based, checksum-verified downloads of licensed recordings, with a separate Fajr azan, local media and URL choices, and recording credits on the Next prayer sensor.
- Added Echo HTTPS verification, optional prayer notifications without speakers, and default reminders and volumes.
- Added Repairs for missing recordings, speakers, Alexa Media Player, FFmpeg and unreachable Echo URLs. Existing configurations retain their settings on upgrade.

## 0.3.0

- Added a schedule for Quran recitations and adhkar: fixed-time, weekly, or relative to a prayer, with presets for Al-Kahf on Friday, Al-Mulk after Isha, morning and evening adhkar, and weekly Al-Baqarah. The azan always interrupts a recitation.

## 0.2.0

- Added the Hijri date sensor and Ramadan binary sensor with a local moon-sighting adjustment.
- Added optional suhoor and iftar duas before the Fajr and Maghrib azans and a separate suhoor wake-up reminder.
- Updated the Makkah method to calculate Isha 120 minutes after Maghrib during Ramadan.

## 0.1.0

- Added offline prayer calculations with 23 method choices, including custom angles, and timestamp sensors for each prayer, sunrise, and the next prayer.
- Added per-prayer azan, reminder, and dua playback for Amazon Echo and Home Assistant media players.
- Added Echo audio normalization, automatic splitting, content-hashed caching, and reminder chimes.
- Added persistent prayer and reminder switches, travel mute, test buttons, playback actions, and restart recovery.
- Added English and Arabic translations, a standalone automation blueprint, and CI tests against independent reference times.
