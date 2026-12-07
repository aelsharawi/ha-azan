# Azan for Home Assistant

Azan plays the Islamic call to prayer on Amazon Echo and Home Assistant media players. It computes prayer times locally from your location and time zone. You choose the recordings, speakers, and volume for each prayer.

## Features

- Five daily prayer times, sunrise, and a next-prayer timestamp with `next_prayer` and `next_time` attributes.
- A Hijri date sensor and Ramadan binary sensor based on the Umm al-Qura calendar, with a local moon-sighting adjustment.
- Suhoor and iftar duas before the Fajr and Maghrib azans in Ramadan, plus an optional suhoor wake-up reminder.
- Quran and adhkar schedules with fixed times, weekly repeats, prayer-relative offsets, and five presets.
- 23 calculation method choices including custom angles, Shafi or Hanafi Asr, high-latitude adjustments, and per-prayer minute offsets.
- Separate recordings for each azan, reminder, and dua, including a dedicated Fajr azan.
- Multiple speakers with volume overrides, volume restoration, and optional offline-speaker notifications.
- Persistent azan and reminder switches, a travel mute, test buttons, playback actions, and restart recovery.
- English and Arabic interface translations.

## Requirements

- Home Assistant **2024.12.0** or later.
- One or more `media_player` entities that can play a recording URL, or Echo entities provided by Alexa Media Player.
- For Echo, FFmpeg and a public HTTPS URL for your converted clips. FFmpeg is preinstalled in the Home Assistant OS and Container images. [Home Assistant FFmpeg documentation](https://www.home-assistant.io/integrations/ffmpeg/)

## Install

### Home Assistant Marketplace (2026.11 and later)

[![Open Azan in the Home Assistant Marketplace](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=aelsharawi&repository=ha-azan&category=integration)

1. Open the button, or go to **Settings → Marketplace → Add from link** and enter `https://github.com/aelsharawi/ha-azan`.
2. Connect GitHub if prompted. If Home Assistant asks for a type, select **Integration**.
3. Open **Azan**, select **Install**, and restart Home Assistant when prompted.
4. Open **Settings → Devices & services → Add integration** and select **Azan**.

If you already installed Azan through HACS, Home Assistant migrates it to Marketplace when you update to 2026.11. [Home Assistant Marketplace instructions](https://www.home-assistant.io/integrations/marketplace/#coming-from-hacs)

### HACS (Home Assistant 2024.12 through 2026.10)

1. In HACS, open the menu and choose **Custom repositories**.
2. Add `https://github.com/aelsharawi/ha-azan` with category **Integration**.
3. Download **Azan**, restart Home Assistant, then add **Azan** in **Settings → Devices & services**.

### Manual installation

1. Copy the repository’s `custom_components/azan` directory to `<config>/custom_components/azan`.
2. Restart Home Assistant and add **Azan** in **Settings → Devices & services**.

## Configuration

1. Add the integration. Confirm the location, IANA time zone such as `Africa/Cairo`, calculation method, Asr school, and high-latitude rule. Select **Custom angles** to enter Fajr and Isha angles.
   <!-- screenshot: location and calculation settings -->
2. Open **Configure → Settings** on the Azan entry. In **Recordings**, enter an HTTP(S) URL or a file under `/config/www`, for example `/config/www/azan/recordings/fajr.mp3` or `/local/azan/recordings/fajr.mp3`. A path relative to `www` also works. Set an azan source for each prayer you want played. Leave optional reminder or dua recordings blank to skip them.
   <!-- screenshot: per-prayer audio settings -->
3. In **Speakers**, select your media players. Azan suggests the Echo playback type for entities supplied by Alexa Media Player. Confirm the playback type and optionally override the volume per speaker. Set the offline wait, volume restoration, and an optional failure action such as `notify.mobile_app_phone`. For Echo, supply a public HTTPS base URL if Home Assistant cannot find one.
   <!-- screenshot: speaker selection and Alexa configuration -->
4. In **Prayer timing and volume**, set offsets, reminder lead times, and volume, including the default recitation volume (40%). Reminders default to 15 minutes before the prayer when a recording is configured. Set the lead to zero to turn off a reminder. The per-prayer switches can temporarily disable azans and their reminders. Turn on **Mute (travel or today)** to pause automatic playback. Test buttons and manual playback actions remain available while muted.
   <!-- screenshot: timing settings and test buttons -->
5. In **Ramadan**, optionally add the suhoor and iftar duas, set a suhoor wake-up reminder, or adjust the Hijri date.

If you create the `www` directory for the first time, restart Home Assistant so it serves the files under `/local/`. Keep recordings in a folder you intend the speakers to access. [Home Assistant static file hosting](https://www.home-assistant.io/integrations/http/#hosting-files)

### Where to get recordings

Use recordings you made or have the rights to use. Many sites forbid redistribution, and the right to listen to a recording does not necessarily include the right to serve it publicly. Azan ships no audio and only downloads the URLs you enter when preparing Echo copies.

## Ramadan

- During Ramadan, Azan plays the configured suhoor dua immediately before the scheduled Fajr azan and the iftar dua immediately before the scheduled Maghrib azan. The usual per-prayer dua follows the azan. The clips use the same speakers and volume settings.
- For a separate suhoor wake-up, add a recording and set a lead time of 1 to 120 minutes before Fajr. A lead time of zero turns it off. The Fajr azan switch also controls this reminder.
- **Hijri adjustment** adds up to two days in either direction to the Umm al-Qura date to match your local moon sighting. Set `+1` when your local Hijri date is a day ahead. The Hijri date and Ramadan sensors update at local midnight. Fajr and Maghrib on the same civil day use the same fasting date.
- For the Makkah calculation method, Isha is 120 minutes after Maghrib during Ramadan and 90 minutes after Maghrib the rest of the year, before per-prayer offsets. This rule and the calendar sensors follow the adjustment even when automatic Ramadan recordings are disabled.

## Quran and adhkar schedule

Open **Configure → Quran and adhkar schedule** to add a preset or create a custom schedule. Enter your own recording source, adjust the schedule, and select **Save and finish**. Azan includes these presets:

| Preset | Schedule |
| --- | --- |
| Surat Al-Kahf | Friday at 10:00 |
| Surat Al-Mulk | 30 minutes after Isha |
| Morning adhkar | 06:30 daily |
| Evening adhkar | 20 minutes after Asr |
| Surat Al-Baqarah | Saturday at 21:00 |

Choose a fixed local time or an offset of up to 180 minutes before or after Fajr, sunrise, Dhuhr, Asr, Maghrib, or Isha. Prayer-relative times stay within the local day used to calculate the prayer. Leave weekdays empty for daily playback, or select specific days. You can limit a schedule to Ramadan and set its own volume. A speaker's volume override takes precedence.

Each schedule has an on/off switch and a **Play** button. The **Next recitation** sensor shows the next enabled occurrence and its name and ID. Mute pauses automatic recitations, and the button and `azan.play_recitation` action can still play them. An azan sequence or a prayer or suhoor reminder interrupts a recitation, which does not resume. Recitations skip their turn whenever Azan is already playing.

Azan automatically splits long Echo recordings into clips. Echo can take several minutes to prepare a recording such as Al-Baqarah. For large files, put the original under Home Assistant's `www` folder or use a reliable host that can serve the full file. Echo preparation downloads up to 300 MiB per source. Echo needs public HTTPS access to the converted clips. Other media players fetch the original recording directly.

## Speaker notes

- **Amazon Echo** requires Alexa Media Player. Echo fetches audio from a **public HTTPS URL with a valid certificate**, such as Home Assistant Cloud (Nabu Casa) or your own reverse proxy. For a dedicated reverse proxy, only `/local/azan/` needs to be exposed for Azan. Enter the base URL without `/local/`. Azan sends an SSML `<audio>` tag through `notify.alexa_media` because Echo cannot play an arbitrary MP3 URL through Alexa Media Player’s standard `play_media` action. FFmpeg converts each recording to 24 kHz mono MP3 at 48 kbps, splits recordings near the 240-second limit, and writes content-hashed files under `www/azan/cache` so Echo fetches revised audio. Reminders use an announcement chime and a short silence before the recording. [Alexa Media Player](https://github.com/alandtse/alexa_media_player)
- **Google Nest and Cast** fetch the URL from the speaker. For local recordings, configure a Home Assistant internal URL the Cast device can reach.
- **Sonos** plays the recording as normal media (not announcement mode, which does not report when it ends). The speaker needs network access to the original recording URL.
- **AirPlay and HomePod** need an AirPlay-capable Home Assistant media player that accepts URLs, such as a compatible player exposed by Music Assistant.
- **Music Assistant** works through a `media_player` entity that accepts the configured recording URL. VLC, MPD, Squeezelite, and ESPHome media players can use the same path when their integration supports URL playback.
- **Bluetooth speakers** can be paired with the host running the player. Expose that player to Home Assistant through MPD, VLC, Music Assistant, or Squeezelite, according to your host and audio setup. An ESPHome media player is another option.

## Actions and events

Use `azan.play` with a `prayer` of `fajr`, `dhuhr`, `asr`, `maghrib`, or `isha` and a `kind` of `azan`, `reminder`, `dua`, `ramadan_dua`, or `suhoor`. Use `ramadan_dua` with `fajr` for the suhoor dua or `maghrib` for the iftar dua. Use `suhoor` with `fajr` for the wake-up reminder. You can test these recordings year-round, even while muted.

Use `azan.play_recitation` with a `recitation_id` or a unique `name`. For either play action, omit the optional `target` field to use all configured speakers. Use `azan.stop` to cancel playback and pending clips. Speakers that support media stop receive a stop request. Scheduled azans wait for current prayer playback to finish. Reminders and manual requests skip while prayer playback is busy. Azans, duas, and reminders can take over from a recitation.

```yaml
action: azan.play
data:
  prayer: fajr
  kind: azan
  target:
    - media_player.living_room
```

The `azan_event` event carries `kind`, `phase` (`start` or `end`), and `entry_id`. Prayer events (`azan`, `reminder`, `dua`, `ramadan_dua`, and `suhoor`) include `prayer`. Events with `kind: recitation` include `recitation_id` and `name`, and their end event has `interrupted: true` if playback was cut short. If a speaker stays offline past the configured wait, `azan_speaker_unavailable` includes the same recording identifiers and a `speaker` field.

Replace the example entities and phone action below with your own. This automation pauses a TV, dims the living room lights, and sends a push notification when an azan starts.

```yaml
alias: When the azan starts
triggers:
  - trigger: event
    event_type: azan_event
    event_data:
      kind: azan
      phase: start
actions:
  - parallel:
      - action: media_player.media_pause
        target:
          entity_id: media_player.living_room_tv
      - action: light.turn_on
        target:
          entity_id: light.living_room
        data:
          brightness_pct: 25
      - action: notify.mobile_app_phone
        data:
          message: "It is time for {{ trigger.event.data.prayer | title }}."
mode: single
```

## Blueprint alternative

If you already use Home Assistant’s Islamic Prayer Times integration, import [Azan on a media player](https://github.com/aelsharawi/ha-azan/blob/main/blueprints/automation/azan/azan_on_media_player.yaml) in **Settings → Automations & scenes → Blueprints**. Select its five prayer timestamp sensors, your media player target, the azan URL, optional Fajr URL, and volume. This standalone automation uses `media_player.play_media` and works with speakers that accept the recording URL through that action. [Islamic Prayer Times documentation](https://www.home-assistant.io/integrations/islamic_prayer_times/)

## Restart recovery

Azan records active playback, pending duas, and original speaker volumes in Home Assistant storage. Recovery starts 45 seconds after Home Assistant starts. It restores saved volumes first, then chooses the applicable action.

- Replay an interrupted, enabled azan once if both the scheduled prayer time and the playback start are at most six minutes old. If playback was interrupted during the Ramadan dua, recovery starts with the azan. A normal per-prayer dua can follow the replay.
- Play a pending dua on its own if it was due at most ten minutes ago or is due within the next five minutes. A future dua waits until its due time.
- Recover a missed enabled reminder if it was due in the last four minutes and no higher-priority recovery applies.
- Restore saved speaker volumes and clear playback state after an interrupted recitation. The recitation will play again at its next scheduled occurrence.

A completed azan stays completed even if its dua was pending. The mute switch also applies to automatic recovery.

## FAQ

**Does Azan need the internet to calculate prayer times?** The calculations run locally. Playback needs whatever connectivity your sources and speakers require.

**What happens at extreme latitudes?** High-latitude rules adjust twilight using the length of the night. When a solar event has no calculation and there is no sunrise or sunset from which to adjust it, its timestamp is unknown and no audio is scheduled for it.

**How do I use the same recording for several prayers?** Enter the same source for those prayers. Echo preparation converts identical sources with the same lead-in once per setup.

## Troubleshooting

- **Times differ from the local timetable by a minute.** Verify the time zone and calculation method, then use the per-prayer offsets to match your timetable.
- **Alexa says “Sorry, I’m having trouble accessing…”** Open the generated HTTPS clip URL from outside your home network. Check the certificate, authentication settings, and that the response is the MP3 file. Check Home Assistant logs for conversion errors.
- **Nothing plays.** Check the mute and prayer switches, confirm the clip has a source, and press the test button. Check whether the speaker is unavailable and review the offline notification or the Home Assistant logs.
- **A generic speaker cannot open a local recording.** Verify that it can reach the Home Assistant internal URL, including the host, port, and `/local/` path.

## Arabic summary / ملخص بالعربية

<div dir="rtl" lang="ar">

تضيف هذه الإضافة الأذان إلى هوم أسيستنت. تحسب مواقيت الصلاة محليًا بحسب موقعك والمنطقة الزمنية، وتشغّل التسجيلات التي تختارها على مكبرات إيكو ومشغلات الوسائط المتوافقة. يمكنك تخصيص أذان الفجر، وتشغيل تذكير قبل الصلاة ودعاء بعدها، وضبط مستوى الصوت أو كتم التشغيل التلقائي مؤقتًا. أضف تسجيلات تملك حق استخدامها، ثم جرّب التشغيل من أزرار الاختبار.

تعرض الإضافة التاريخ الهجري وتبيّن ما إذا كان اليوم من رمضان، مع إمكانية تعديل التاريخ ليتوافق مع رؤية الهلال في بلدك. في رمضان يمكنك تشغيل دعاء السحور قبل أذان الفجر ودعاء الإفطار قبل أذان المغرب، وضبط تذكير اختياري للاستيقاظ للسحور.

يمكنك جدولة تلاوات القرآن وأذكار الصباح والمساء في وقت ثابت أو قبل الصلاة أو بعدها، مع جداول جاهزة لسور الكهف والملك والبقرة. يوقف الأذان أو التذكير التلاوة الجارية، ويأتي موعد تشغيلها التالي بحسب الجدول.

</div>

[Credits](CREDITS.md) · [MIT License](LICENSE)
