# Changelog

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
