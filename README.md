# Azan for Home Assistant

Azan plays the Islamic call to prayer on Amazon Echo and Home Assistant media players. It computes prayer times locally from your location and time zone. You choose the recordings, speakers, and volume for each prayer.

## Features

- Five daily prayer times, sunrise, and a next-prayer timestamp with `next_prayer` and `next_time` attributes.
- A Hijri date sensor and Ramadan binary sensor based on the Umm al-Qura calendar, with a local moon-sighting adjustment.
- Suhoor and iftar duas before the Fajr and Maghrib azans in Ramadan, plus an optional suhoor wake-up reminder.
- A separate azan for Friday Dhuhr (Jumu'ah) and an extra, earlier Friday reminder.
- Quran and adhkar schedules with fixed times, weekly repeats, prayer-relative offsets, and five presets.
- 23 calculation method choices including custom angles, Shafi or Hanafi Asr, high-latitude adjustments, and per-prayer minute offsets.
- Guided setup with detected speakers, licensed recordings, and a dedicated Fajr azan.
- Separate recordings for each azan, reminder, and dua.
- Multiple speakers with volume overrides, volume restoration, and optional offline-speaker notifications.
- Persistent azan and reminder switches, a travel mute, test buttons, playback actions, and restart recovery.
- English and Arabic interface translations.

## Requirements

- Home Assistant **2024.12.0** or later.
- For audio playback, a `media_player` entity that can play a recording URL or an Echo entity from Alexa Media Player. Without a speaker, the wizard sets up Home Assistant notifications.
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

## Click-through setup

### Setup video

[![Watch the one-minute setup video](docs/setup-video.jpg)](https://github.com/aelsharawi/ha-azan/releases/download/v0.4.1/azan-setup.mp4)

A one-minute narrated walkthrough of the wizard, with captions. [Download or play the MP4](https://github.com/aelsharawi/ha-azan/releases/download/v0.4.1/azan-setup.mp4) (1080p, 3.8 MB).

Add **Azan** from **Settings → Devices & services → Add integration**. The defaults work with a detected speaker that can reach Home Assistant. Each screen is ready to submit.

1. **Location.** Review today’s five prayer times. The wizard uses Home Assistant’s coordinates, time zone and country. It suggests a calculation method, Asr school and a high-latitude adjustment when needed. Turn on **Advanced** to edit these settings or enter custom Fajr and Isha angles.
   <!-- screenshot: wizard location and today's prayer times -->
2. **Speakers.** Approve the detected speakers. The list identifies Echo, Cast, Sonos, AirPlay, Music Assistant, ESPHome and generic players. Groups, TVs and unavailable players can be selected manually. With no speakers selected, Home Assistant sends a notification at prayer time.
   <!-- screenshot: wizard speaker approval -->
3. **Recordings.** Submit **Download now** to approve the recommended recordings and their licences. Fajr has its own azan. The wizard verifies each download and saves it to `/config/www/azan/packs`. Select **Choose recordings per prayer or change storage** to swap voices, mix licensed and personal recordings, or use the configured local media directory (typically `/media/azan`). You can also choose existing MP3, M4A, OGG or WAV files from Home Assistant media or `/config/www/azan`, or enter HTTP(S) URLs. Add your own dua recording if you want one to play after the azan. [Recording credits](CREDITS.md#licensed-voice-catalogue)
   <!-- screenshot: wizard recording licence and download consent -->
4. **Echo access.** If you selected an Echo, the wizard can check your saved address, Home Assistant Cloud, or your configured external HTTPS address. If the check fails, you can retry with a public HTTPS address or continue without Echo. If the address works from outside your home network, choose **Use this URL anyway** to keep your Echo speakers.
   <!-- screenshot: wizard Echo reachability result -->
5. **Reminders and volume.** By default, Azan plays a short chime or sends a notification 15 minutes before each prayer except Fajr. It plays a dua when a recording is selected, restores the previous speaker volume, and uses 50% for Fajr and 70% for other prayers.
   <!-- screenshot: wizard reminders and volumes -->
6. **Test and finish.** Choose a prayer volume for the six-second test chime or skip directly to finish. Speakers that do not report their volume play at their current level. The result shows which media players reported playback and which Echo devices accepted the request. Listen for the chime to verify Echo playback.
   <!-- screenshot: wizard playback results -->

Home Assistant serves the web-folder copies under `/local/azan/` without a login. Private media keeps originals in the configured media directory. Echo still needs public HTTPS access to the converted copies. Recording credits appear in the `voice_attributions` attribute of the **Next prayer** sensor.

After setup, **Configure → Play a speaker test** repeats the chime. Leave **Test volume** empty to use saved levels. A test volume applies only to that preview. If you hear the chime on an Echo, select **I heard the chime on Echo**. **Configure → Device and dashboard card** provides a link to the device and a card using your current entity IDs.

Open **Configure → Re-run setup wizard** to revisit setup, or **Download more voices** to change recordings. **Settings** still gives you per-prayer audio, timing, volume and per-speaker overrides, failure notifications, and Ramadan settings. Use the prayer switches to pause individual azans and their reminders, or **Mute (travel or today)** to pause automatic playback. Test buttons and manual playback actions remain available while muted.

## Jumu'ah

Open **Configure → Jumu'ah (Friday) azan and reminder**:

- **Friday azan** replaces the Dhuhr azan on Fridays. Leave it blank to keep the regular one.
- **Jumu'ah reminder lead time** adds a reminder on Fridays, for example 30 minutes before. It plays in addition to the regular Dhuhr reminder. Zero turns it off. If both have the same lead time, only the Jumu'ah reminder plays.
- **Jumu'ah reminder** is the recording for that reminder. If it is blank, Azan uses the Dhuhr reminder, or a chime if there is none.

Press **Test Friday azan** on the Azan device page to hear the Friday recording on any day.

Volume, offset, and the dua follow the Dhuhr settings. The Dhuhr azan and reminder switches also control the Friday azan and reminder.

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

Use `azan.play` with a `prayer` of `fajr`, `dhuhr`, `asr`, `maghrib`, or `isha` and a `kind` of `azan`, `reminder`, `dua`, `ramadan_dua`, `suhoor`, `jumuah_azan`, or `jumuah_reminder`. Use the `jumuah_` kinds with `dhuhr`. Use `ramadan_dua` with `fajr` for the suhoor dua or `maghrib` for the iftar dua. Use `suhoor` with `fajr` for the wake-up reminder. You can test these recordings year-round, even while muted.

Use `azan.play_recitation` with a `recitation_id` or a unique `name`. For either play action, omit the optional `target` field to use all configured speakers. Use `azan.stop` to cancel playback and pending clips. Speakers that support media stop receive a stop request. Scheduled azans wait for current prayer playback to finish. Reminders and manual requests skip while prayer playback is busy. Azans, duas, and reminders can take over from a recitation.

```yaml
action: azan.play
data:
  prayer: fajr
  kind: azan
  target:
    - media_player.living_room
```

The `azan_event` event carries `kind`, `phase` (`start` or `end`), and `entry_id`. Prayer events (`azan`, `reminder`, `dua`, `ramadan_dua`, `suhoor`, and `jumuah_reminder`) include `prayer`. The automatic Friday azan has `kind: azan`. Events with `kind: recitation` include `recitation_id` and `name`, and their end event has `interrupted: true` if playback was cut short. If a speaker stays offline past the configured wait, `azan_speaker_unavailable` includes the same recording identifiers and a `speaker` field.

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
- Recover a missed enabled reminder if it was due in the last four minutes, the prayer is still ahead, and no higher-priority recovery applies. Notifications show the remaining minutes. A reminder stops waiting for an offline speaker at prayer time.
- Restore saved speaker volumes and clear playback state after an interrupted recitation. The recitation will play again at its next scheduled occurrence.

A completed azan stays completed even if its dua was pending. The mute switch also applies to automatic recovery.

## FAQ

**Does Azan need the internet to calculate prayer times?** The calculations run locally. Playback needs whatever connectivity your sources and speakers require.

**What happens at extreme latitudes?** High-latitude rules adjust twilight using the length of the night. When a solar event has no calculation and there is no sunrise or sunset from which to adjust it, its timestamp is unknown and no audio is scheduled for it. During polar night, Asr has no shadow-based time if the sun stays below the horizon.

**How do I use the same recording for several prayers?** Enter the same source for those prayers. Echo preparation converts identical sources with the same lead-in once per setup.

## Troubleshooting

For a support request, open **Settings → Devices & services → Azan** and choose **Download diagnostics** from the entry menu. The Azan summary reports missing prayer times, schedule and speaker counts, mute status and playback settings. It omits coordinates, exact prayer times, names, entity IDs, paths and recording URLs. Home Assistant adds system and integration details. Review the file before sharing it.

- **The azan plays but the dua is missing.** On a standard media player, Azan waits for the speaker to report playback starting and ending. If either check times out, Azan skips the follow-up dua on that speaker. Check its state history and the Home Assistant logs.
- **Times differ from the local timetable by a minute.** Verify the time zone and calculation method, then use the per-prayer offsets to match your timetable.
- **Alexa says “Sorry, I’m having trouble accessing…”** Open the generated HTTPS clip URL from outside your home network. Check the certificate, authentication settings, and that the response is the MP3 file. Check Home Assistant logs for conversion errors.
- **Nothing plays.** Check the mute and prayer switches, confirm the clip has a source, and press the test button. Check whether the speaker is unavailable and review the offline notification or the Home Assistant logs.
- **A generic speaker cannot open a local recording.** Verify that it can reach the Home Assistant internal URL, including the host, port, and `/local/` path.

## Arabic summary / ملخص بالعربية

<div dir="rtl" lang="ar">

بعد إضافة «الأذان» من «الإعدادات ← الأجهزة والخدمات»، يعرض معالج الإعداد مواقيت اليوم وفق موقع هوم أسيستنت والمنطقة الزمنية والبلد. راجع المواقيت، ثم وافق على مكبرات الصوت المكتشفة، واختر تنزيل التسجيلات المرخّصة، ومنها أذان مستقل للفجر. يمكنك أيضًا اختيار ملفات موجودة على هوم أسيستنت أو إدخال روابط. إذا اخترت إيكو، يتحقّق المعالج من إمكانية وصوله إلى الصوت عبر HTTPS. بعدها يمكنك ضبط التذكيرات ومستويات الصوت، وتشغيل نغمة اختبار قصيرة، ثم إكمال الإعداد. إذا لم تختر مكبرات، تصلك إشعارات الصلاة داخل هوم أسيستنت. [شاهد فيديو الإعداد (دقيقة واحدة، بالإنجليزية مع نص مكتوب على الشاشة)](#setup-video).

التذكير مفعّل افتراضيًا قبل الصلاة بـ١٥ دقيقة عدا الفجر. يمكنك إضافة تسجيل دعاء لتشغيله بعد الأذان. لتغيير الاختيارات لاحقًا، افتح «تهيئة» واختر «إعادة تشغيل معالج الإعداد» أو «تنزيل المزيد من التسجيلات».

تعرض الإضافة التاريخ الهجري وتبيّن ما إذا كان اليوم من رمضان، مع إمكانية تعديل التاريخ ليتوافق مع رؤية الهلال في بلدك. في رمضان يمكنك تشغيل دعاء السحور قبل أذان الفجر ودعاء الإفطار قبل أذان المغرب، وضبط تذكير اختياري للاستيقاظ للسحور.

يمكنك جدولة تلاوات القرآن وأذكار الصباح والمساء في وقت ثابت أو قبل الصلاة أو بعدها، مع جداول جاهزة لسور الكهف والملك والبقرة. يوقف الأذان أو التذكير التلاوة الجارية، ويأتي موعد تشغيلها التالي بحسب الجدول.

</div>

[Credits](CREDITS.md) · [MIT License](LICENSE)
