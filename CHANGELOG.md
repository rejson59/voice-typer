# Historia zmian — VoiceTyper

Wszystkie istotne zmiany w projekcie. Format luźno oparty o [Keep a Changelog](https://keepachangelog.com/pl/1.1.0/),
wersjonowanie według [SemVer](https://semver.org/lang/pl/). Każde wydanie ma numer builda
(`vX.Y.Z-build.N`) — updater oferuje nowszy build także w obrębie tej samej wersji semantycznej.

## [2.13.0] — chmura jako pierwszy wybór

### Dodane
- **Groq Whisper Cloud na pierwszym miejscu** w ustawieniach STT (whisper-large-v3-turbo — jak dyktowanie w klawiaturach mobilnych: ok. 1 s odpowiedzi, duża jakość polszczyzny, zero dużych plików na dysku). Lokalne opcje STT (whisper.cpp, faster-whisper-server) zostają w menu jako ścieżki boczne, a Offline dalej jest wyraźnie wyróżnione.
- **Pierwsza konfiguracja (onboarding)** — nowy krok wyboru silnika: jedno naciśnięcie, wybierz chmurę Groq (zalecane) albo offline z pobraniem lokalnego modelu; klucz Groq uzupełnisz w ustawieniach Mowa i AI.
- **Dysk bez dużych plików** — przy aktywnym silniku chmurowym karta lokalnych modeli pokazuje łączną zajmowaną objętość (plików / MB) i oferuje **usunięcie wszystkich jednym kliknięciem** (dwukrotne kliknięcie jako potwierdzenie), tak żeby lokalne modele nie wisiały na komputerze po przejściu na chmurę.
- Pobieranie lokalnego modelu przełącza silnik na offline (offline intent) — tak żeby nie było rozbieżnych sygnałów po instalacji.

## [2.12.0] — kontekst per aplikacja i nauka z korekt

### Dodane
- `AppProfile.terms`: lista terminów (max 12, po 40 znaków) wstrzykiwana do promptu modelu
  **przed** słownikiem osobistym, wyłącznie gdy okno pasuje do profilu. `profile_terms` (stan
  przejściowy) trafia do `stt_context_terms()` jako pierwsza kategoria — podpowiedź działa tylko
  w pasującym oknie. `parse_term_list()` normalizuje tekst (trim, dedupe bez wielkości liter, limity).
- Pole **Terminy** w edytorze profilu z licznikiem, ile terminów realnie wejdzie do promptu.
- Szablony profili mają przykładowe terminy (Slack/Teams → `Slack, Teams, Discord`; edytor →
  `commit, rebase, null, None`).
- Nauka z korekt w dokumentach: słowo, które zostaje wpisane jako korekta wstawionego przez aplikację
  tekstu (w ciągu 30 s od wstawienia, bez powinowactwa do słownika), trafia do zatwierdzenia od razu
  zamiast czekać na trzy niezależne wystąpienia. Wynik brzmi: poprawka wstawionego przez aplikację
  tekstu jest zapamiętywana natychmiast.
- Tygodniowy raport „Zaoszczędzono" na dashboardzie: chip „Ten tydzień" + rozpiska (dyktowania,
  słowa, oszczędność czasu) liczone na bieżący tydzień ISO, z lazy reset po tygodniu przeminiętym.

### Poprawione
- „Dodaj dla <aplikacja>” tworzył duplikaty przy każdym kliknięciu. Teraz sprawdza istniejące
  profile (po dopasowaniu po nazwie procesu), wyświetla banner `Info` gdy profil istnieje, a przy
  dodaniu informuje, żeby uzupełnić terminy w edytorze.

## [2.11.0] — podpisywanie kodu

### Dodane
- `scripts/sign-file.ps1`: podpisywanie Authenticode w dwóch wariantach — Azure Trusted Signing
  (klucz w HSM, certyfikat krótkoterminowy odnawiany automatycznie) i certyfikat PFX z sekretów.
- Exe jest podpisywany **przed** spakowaniem do instalatora, każdy podpis ma timestamp, a
  `signtool verify /pa` przerywa build, gdy podpis jest niepoprawny.
- `SIGNING.md`: instrukcja konfiguracji obu wariantów, tabela sekretów, weryfikacja u siebie.
- Nowy przełącznik `build.ps1 -SkipSign` dla buildów lokalnych.

### Uwaga
Bez ustawionych sekretów build zachowuje się dokładnie jak wcześniej (pliki niepodpisane, log
zawiera `[SKIP] Brak konfiguracji podpisu`).

## [2.10.0] — higiena wydania

### Dodane
- `Cargo.lock` w repozytorium: CI generuje go przy pierwszym buildzie i commituje, a każdy kolejny
  build używa `--locked`, więc aktualizacja zależności nigdy nie dzieje się „przy okazji".
- Dependabot (cargo + GitHub Actions): tygodniowe PR-y pogrupowane, z ignorowaniem majorów dla
  `egui`, `eframe`, `whisper-rs`/`whisper-rs-sys` (wymagają ręcznych testów audio i UI).
- `cargo clippy` i `cargo audit` w CI w trybie **doradczym** — raport i ostrzeżenia bez blokowania
  wydania, gotowe do zaostrzenia po wyczyszczeniu backlogu.
- Ten plik.

## [2.9.0] — wygody codzienne

### Dodane
- Pobieranie modeli Ollamy jednym kliknięciem (`POST /api/pull` na wątku tła, lista modeli odświeża
  się po zakończeniu).
- „Sprawdź klucz" przy polu klucza Groq (STT i korekta AI) — zapytanie o listę modeli, bez audio.
- Przenośny eksport/import słownika i profili (JSON bez kluczy, statystyk i historii); import scala
  i nigdy nie usuwa istniejących wpisów.
- „Kopiuj diagnostykę": wersja, silnik, model, tryb GPU, RTF i ostatnie 40 wpisów logu do schowka.

### Poprawione
- Import kopii konfiguracji gubił klucz `faster_whisper_api_key`.

## [2.8.0] — alternatywny silnik STT

### Dodane
- Silnik `faster-whisper-server (lokalny)`: obsługa API OpenAI (`/v1/audio/transcriptions`) oraz
  whisper.cpp (`/inference`) po jednym adresie bazowym.
- Auto-detekcja serwera na portach 8000/8001/8080 i test połączenia z listą modeli.
- Opcjonalny klucz API serwera, szyfrowany DPAPI.

## [2.7.0] — GPU (Vulkan)

### Dodane
- Feature `gpu-vulkan`: instalator zawiera silnik Vulkan, a whisper.cpp sam wraca do CPU, gdy karta
  jest niedostępna — jeden instalator dla wszystkich komputerów.
- `vulkan-1.dll` dołączony do instalatora (start nie zależy od systemowej kopii loadera).
- Przełącznik „Używaj GPU (Vulkan)" i wiersz „Tryb obliczeń" w diagnostyce.

## [2.6.0] — podgląd na żywo

### Dodane
- Rosnące zdanie w HUD (`tiny`/`base-q5_1`, 2 wątki, adaptacyjny interwał) — wyłącznie podgląd,
  do dokumentu trafia tekst po pauzie.
- Gotowe szablony profili: Slack/Teams/Discord, poczta, edytor kodu/terminal.
- Po benchmarku aplikacja proponuje lżejszy model, gdy obecny nie nadąża za mową.

## [2.5.0] — praca w tle i kontekst

### Dodane
- Korekta AI w tle (tekst wpada od razu, poprawka po chwili, anulowana każdym klawiszem).
- Profile per aplikacja (format, AI, instrukcja dla modelu).
- Słownik osobisty uczący się z pisanych słów.
- HUD z podglądem wpisanego tekstu.

## [2.4.0] — fundamenty

### Dodane
- Model Whisper wczytywany w tle (pierwsze dyktowanie nie płaci za start).
- Kwantyzowane modele Q5 z presetami Szybkość/Zbalansowany/Jakość.
- Cofanie ostatniego dyktowania (`Ctrl+Alt+Backspace`).
- Diagnostyka RTF i benchmark 10 s.
