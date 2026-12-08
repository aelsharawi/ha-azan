# Credits

- **Smart Azan** inspired reminders before the azan, per-prayer muezzin choices, and dua after the azan. Azan is unaffiliated with Smart Azan and uses none of its audio or code.
- **Home Assistant Islamic Prayer Times** inspired Azan and provided a reference for calculation methods. The blueprint uses its timestamp sensors. [Integration documentation](https://www.home-assistant.io/integrations/islamic_prayer_times/)
- **prayer_times_calculator_offline** (MIT) generated the independent reference fixtures used by the tests. [Source repository](https://github.com/cpfair/prayer-times-calculator-offline)
- **hijridate** (MIT) provides Umm al-Qura calendar conversions. [Source repository](https://github.com/dralshehri/hijridate)
- **PrayTimes.org**, by Hamid Zarrabi-Zadeh, published the astronomical calculation algorithm followed by `prayer_times.py`. [Calculation documentation](https://praytimes.org/docs/calculation)
- **Aladhan API**, by islamic-network, is a reference for method parameters and per-method minute adjustments. [Calculation methods](https://aladhan.com/calculation-methods)
- **Alexa Media Player**, by alandtse and contributors, provides the Home Assistant actions required for Amazon Echo playback. [Source repository](https://github.com/alandtse/alexa_media_player)
## Licensed voice catalogue

The setup wizard downloads the selected recordings with permission and verifies each file against its catalogue checksum. Echo playback uses a converted copy, with splitting or reminder lead-ins where needed.

- **Malmö Mosque Fajr**, recited by Besim Azemi and recorded by Islamic Center Malmö. The download uses bayt’s audio-only excerpt, trimmed, faded and AAC-encoded. [Original on Wikimedia Commons](https://commons.wikimedia.org/wiki/File:Eid_al-Fitr_Fajr_azan_at_Malm%C3%B6_Mosque_-_19_August_2012.webm) · [bayt attribution](https://bayt.faith/sources) · [CC BY 3.0](https://creativecommons.org/licenses/by/3.0/)
- **Beautiful adhan**, by Adam-synagda. The download uses the Wikimedia Commons MP3 transcode. [Wikimedia Commons](https://commons.wikimedia.org/wiki/File:Beautiful_adhan.ogg) · [CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/)
- **The Adhan – Muslim Call to Prayer – Aaqib Azeez**, credited to Atcovi on the file page. [Wikimedia Commons](https://commons.wikimedia.org/wiki/File:The_Adhan_-_Muslim_Call_to_Prayer_-_Aaqib_Azeez.mp3) · [CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/)
- **Call to prayer from the Prophet’s Mosque**, by ejaz215. The download uses the Wikimedia Commons MP3 transcode. [Wikimedia Commons](https://commons.wikimedia.org/wiki/File:33937_ejaz215_call-to-prayer-from-the-prophet-s-mo.ogg) · [CC BY 3.0](https://creativecommons.org/licenses/by/3.0/)
