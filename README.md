# VoiceTyper (Rust · Windows 10/11)

**Minimalistyczna, komercyjnej jakości aplikacja desktopowa do lokalnego dyktowania głosem dla Windows 10/11, napisana w całości w języku Rust.**

- Strona główna i pobieranie: **https://rejson59.github.io/voice-typer/**
- Manifest aktualizacji (JSON): **https://rejson59.github.io/voice-typer/update-manifest.json**
- Najnowsze wydanie: **https://github.com/rejson59/voice-typer/releases/latest**

---

## Najważniejsze cechy

- **100% natywny Rust (`VoiceTyper.exe`)** — błyskawiczny start, minimalne zużycie pamięci RAM, brak Pythona, brak Electrona, brak WebView2 i brak okna konsoli (`windows_subsystem = "windows"`).
- **Jedno źródło prawdy (`product.json`)** — nazwa produktu, `AppId`, GUID instalatora, wersja, wydawca, prawa autorskie, katalogi danych, nazwa skrótu, mutex i adresy URL pochodzą z jednego pliku `product.json` konsumowanego przez `build.rs`, aplikację, `build.ps1` i `installer/VoiceTyper.iss`.
- **Autorski, minimalistyczny interfejs** — neutralna paleta barw z wysokim kontrastem i jednym stonowanym akcentem, tryb **Ciemny / Jasny / Systemowy Windows** (reaguje natychmiast na zmianę motywu systemu, zero białego rozbłysku przy starcie), pełne skalowanie DPI (`PerMonitorV2` 100% / 125% / 150% / 200%).
- **Własny pasek tytułu z natywnym Windows Aero Snap** — ikona i nazwa programu, płynne przeciąganie, dwuklik maksymalizacji, krawędzie zmiany rozmiaru, cienie i zaokrąglone narożniki DWM oraz przyciski minimalizacji/maksymalizacji/zamknięcia.
- **Zasobnik systemowy Windows (Tray) i pływający HUD** — osadzona wielorozmiarowa ikona `.ico` (16×16, 32×32, 48×48, 256×256) z dynamiczną kropką stanu (nagrywanie/przetwarzanie), menu kontekstowe, cichy start w tle oraz niekradnący fokusu pływający HUD u dołu monitora z poziomem głosu na żywo.
- **Dyktowanie na żywo (live) i kopie zapasowe** — zdania pojawiają się w aktywnym oknie już w trakcie mówienia, przy naturalnych pauzach (regulowana czułość 0,4–2,0 s), w ścisłej kolejności chronologicznej i bez przerywania nagrywania; długie wypowiedzi są dzielone na okna ciszy (bez gubienia pierwszych zdań) i wklejane przez schowek z natychmiastowym przywróceniem jego zawartości. Dodatkowo: opcjonalne automatyczne zatrzymywanie po ciszy (VAD Auto-Stop w trybie Przełącznik), tryb kodu, metryka zaoszczędzonego czasu oraz bezpieczny eksport/import kopii konfiguracji JSON (bez kluczy API).
- **Dyktowanie zawsze w wybranym języku** — Whisper dostaje polski kontekst startowy i blokadę języka, więc szum nie zamienia dyktowania w duńskie czy angielskie zdania; fragmenty w obcym języku oraz halucynacje napisów są pomijane, cisza jest wycinana przed transkrypcją, a gdy model nie nadąża za mową, aplikacja sama to zgłasza.
- **Korekta AI, która nie tłumaczy** — odpowiedź modelu ma budżet 9 s (po nim wpisywany jest tekst z rozpoznawania mowy), a odpowiedź przetłumaczona, streszczająca lub odmowna jest odrzucana. Lokalny model jest wczytywany raz po starcie i trzymany w pamięci (keep_alive 30 min).
- **Autokorekta pisania w każdej aplikacji** — działa jak autokorekta w klawiaturze telefonu: po spacji VoiceTyper sam dodaje brakujące polskie znaki („slowo” → „słowo”, „dzien” → „dzień”), poprawia przestawione litery („neiodpowiedniej” → „nieodpowiedniej”) i — opcjonalnie — pojedyncze literówki. Słowniki 30 000 form polskich i 20 000 angielskich są wkompilowane w `.exe`, więc działa w 100% offline; pola haseł, terminale i menedżery haseł są zawsze pomijane, listę „nie poprawiaj tego słowa” prowadzi się w panelu, a każda poprawka pojawia się w pigułce HUD.
- **Szybkość: model w pamięci, presety i pomiar RTF (2.4.0)** — wybrany model Whisper jest wczytywany w tle zaraz po starcie (i po zmianie modelu), więc pierwsze dyktowanie nie czeka 2–5 s na odczyt pliku; zakładka *Mowa i AI* pokazuje status „Model w pamięci”. Nowe kwantyzowane modele **Base Q5** (57 MB) i **Small Q5** (190 MB) są ~3× szybsze od pełnych, a presety **Szybkość / Zbalansowany / Jakość** ustawiają silnik i model jednym kliknięciem. W *System* → *Diagnostyka wydajności* widać RTF (ile sekund pracy kosztuje sekunda mowy), czasy STT/AI ostatniego dyktowania, średnią kroczącą oraz **benchmark 10 s**.
- **Terminy per aplikacja (2.12.0)** — każdy profil może nieść własne terminy (nazwy repozytoriów, nazwiska klientów, kryptonimy), które trafiają do promptu modelu *przed* słownikiem osobistym — tylko w oknie, które pasuje do profilu. Szablony profili przychodzą z gotowymi przykładami, a **„Dodaj dla <aplikacja>”** nie tworzy już duplikatów.
- **Nauka z korekt w dokumentach (2.12.0)** — gdy poprawisz w dokumencie tekst wstawiony przez aplikację (np. naprawisz słowo w mailu po wykonaniu dyktowania), takie słowo przychodzi do zatwierdzenia **od razu**, przy pierwszym wystąpieniu, zamiast czekać na trzy hasła.
- **Tygodniowy raport „zaoszczędzono" (2.12.0)** — statystyki na dashboardzie pokazują nowy chip „Ten tydzień" z zaoszczędzoną kwotą czasu (przy ~130 WPM dyktowania vs ~40 WPM pisania) oraz rozpiskę dyktowań i słów za bieżący tydzień ISO.
- **Chmura jako pierwszy wybór (2.13.0)** — chmura **Groq Whisper Cloud** (whisper-large-v3-turbo) jest teraz pierwszą i wyróżnioną opcją STT — jak dyktowanie w klawiaturze GoBart: ok. 1 s odpowiedzi (vs 2–20 s na CPU), wysoka jakość polszczyzny i zero dużych plików na dysku. Offline zostaje pierwszą ścieżką boczną: silnik lokalny z własną kwantyzacją, **lokalny serwer STT** (faster-whisper-server/Speaches/whisper.cpp) i **lokalny Whisper**. Przy silniku chmurowym karta lokalnych modeli pokazuje łącznie zajęte miejsce i pozwala **usunąć wszystkie pliki jednym kliknięciem** (dwukrotne kliknięcie jako potwierdzenie). Onboarding pyta teraz, czy chcesz chmurę (zalecane), czy offline.
- **Podpisywanie kodu (2.11.0)** — pipeline Authenticode jest gotowy: `scripts/sign-file.ps1` obsługuje **Azure Trusted Signing** (klucz w HSM, certyfikat odnawiany automatycznie) i klasyczny **certyfikat PFX**. Exe jest podpisywany *przed* pakowaniem do instalatora, każdy podpis ma timestamp, a `signtool verify /pa` przerywa build przy złym podpisie. Bez sekretów build działa jak dotąd — instrukcja w [SIGNING.md](SIGNING.md).
- **Jakość wydania (2.10.0)** — `Cargo.lock` jest w repozytorium, a każdy build używa `--locked`, więc wersje zależności nie zmieniają się „przy okazji"; Dependabot pilnuje crate'ów i akcji GitHub (major `egui`/`whisper-rs` świadomie poza automatem), a `cargo clippy` i `cargo audit` raportują w CI w trybie doradczym. Historia zmian: [CHANGELOG.md](CHANGELOG.md).
- **Wygody codzienne (2.9.0)** — pobieranie brakującego modelu Ollamy jednym kliknięciem (`ollama pull` w tle, okno zostaje responsywne, lista modeli odświeża się sama), **test klucza Groq** przy samym polu klucza (zapytanie o listę modeli, zero audio), **przenośny eksport/import słownika i profili** (JSON bez kluczy, statystyk i historii; import scala i niczego nie usuwa) oraz **Kopiuj diagnostykę** — wersja, silnik, RTF i ostatnie 40 wpisów logu w schowku, gotowe do wklejenia w zgłoszeniu.
- **Silnik faster-whisper-server (2.8.0)** — dyktowanie przez lokalny serwer HTTP (`faster-whisper-server`, Speaches, whisper.cpp server): GPU po stronie serwera, zero drugiego stosu w instalatorze. Adres bazowy wystarczy (ścieżka `/v1/audio/transcriptions` albo `/inference` dobierana automatycznie), przycisk **Wykryj serwer** przeskanuje porty 8000/8001/8080, a **Sprawdź połączenie** pokaże listę modeli. Klucz API opcjonalny, szyfrowany DPAPI.
- **GPU przez Vulkan (2.7.0)** — instalator zawiera silnik Vulkan: model liczy się na karcie graficznej (NVIDIA/AMD/Intel), a bez karty, sterownika lub przy braku VRAM whisper.cpp **sam wraca do CPU**. Obok exe jedzie `vulkan-1.dll`, więc start nie zależy od systemowej kopii loadera. Tryb pracy i przełącznik „Używaj GPU (Vulkan)” są w *System → Diagnostyka wydajności*.
- **Podgląd rozpoznawania na żywo (2.6.0)** — pływający HUD pokazuje rosnące zdanie w trakcie mówienia: najlżejszy pobrany model (`tiny`, 2 wątki) rozpoznaje ostatnie ~4 s mowy co ~0,9 s i wyświetla wynik **tylko jako podgląd** — do dokumentu nadal trafia tekst po pauzie, więc pomyłka podglądu nigdy nie wpada do maila. Tempo adaptacyjnie zwalnia, gdy komputer nie nadąża (RTF > 0,33).
- **Gotowe szablony profili (2.6.0)** — Slack/Teams/Discord, poczta (Outlook/Gmail) i edytor kodu/terminal jednym wyborem z listy; każdy szablon ma już ustawiony format, AI Polish i instrukcję dla modelu, a potem można go dowolnie edytować.
- **Automatyczna propozycja modelu (2.6.0)** — po benchmarku 10 s aplikacja porównuje RTF z wagą modelu: jeśli Large v3 Turbo potrzebuje ponad 1,2 s pracy na sekundę mowy, proponuje `base-q5_1`, a przy 0,6–1,2 s — `small-q5_1`. Wystarczy jedno kliknięcie w *System → Diagnostyka wydajności*.
- **Korekta AI w tle (2.5.0)** — rozpoznany tekst jest wpisywany natychmiast, a model poprawia go chwilę później (zamiast trzymać Cię 1–9 s bez tekstu na ekranie). Przepisanie następuje tylko wtedy, gdy kursor wciąż stoi na końcu wstawionego zdania: wystarczy jeden klawisz, zmiana okna albo cofnięcie dyktowania, aby Twoje zmiany miały pierwszeństwo.
- **Profile aplikacji (2.5.0)** — inny format, inne AI Polish i własne wymagania dla modelu w każdym programie. Profil dopasowuje się po nazwie procesu okna (`slack.exe`, `*teams*`, `code.exe`), a przycisk „Dodaj dla…” tworzy go od razu dla aplikacji, w której ostatnio dyktowałeś.
- **Samouczący się słownik osobisty (2.5.0)** — VoiceTyper zapamiętuje słowa pisane z klawiatury, których nie zna żaden słownik (nazwy firm, bibliotek, nazwiska). Po trzech wystąpieniach proponuje je w zakładce *Słownik*; zatwierdzone trafiają do podpowiedzi dla rozpoznawania mowy (Whisper z większym prawdopodobieństwem usłyszy „Kubernetes” niż „kubernet”) i są wykluczone z autokorekty.
- **HUD z podglądem tekstu (2.5.0)** — pływający pasek pokazuje ostatnio rozpoznane słowa na żywo (dwie linie zamiast jednej), więc widać, że dyktowanie działa, jeszcze przed przełączeniem się do okna docelowego.
- **Cofnij ostatnie dyktowanie (`Ctrl+Alt+Backspace`)** — jeden skrót zabiera z dokumentu ostatnio wstawiony tekst; drugie naciśnięcie wpisuje go ponownie, już bez korekty AI. Skrót zmienisz w *System* → *Globalne skróty klawiszowe* (Ctrl+Alt+Backspace, Ctrl+Shift+Backspace, Ctrl+Alt+Z, Ctrl+Shift+Z, Ctrl+Alt+U). Domyślnie nie jest to `Ctrl+Alt+Z`, bo na polskim układzie programisty `AltGr+Z` wpisuje „ż”, a Windows raportuje AltGr właśnie jako Ctrl+Alt.
- **Kanał wydań Stabilne / Testowe** — ustawienie w *System* jest teraz naprawdę podłączone do aktualizatora: kanał *Stabilne* pomija wydania oznaczone jako pre-release, a *Testowe* pokazuje je świadomie; zmiana kanału natychmiast uruchamia sprawdzenie aktualizacji.
- **Blokada wielu instancji (Single Instance)** — Win32 named mutex (`CreateMutexW`); ponowne uruchomienie przywraca i wysuwa istniejące okno na wierzch zamiast otwierać duplikat.
- **Konfiguracja i geometria okna w `%LOCALAPPDATA%\VoiceTyper`** — atomowy zapis (`*.tmp` → `sync_all` → podmiana), bezpieczny fallback przy uszkodzonym JSON, zapamiętywanie pozycji/wymiarów/maksymalizacji z bezpiecznym przywracaniem na widoczny monitor po zmianie ekranów lub DPI, oraz szyfrowanie Windows DPAPI dla kluczy API i opcjonalnej historii.
- **Rotowane logi błędów w `%LOCALAPPDATA%\VoiceTyper\logs\voicetyper.log`** — daty/godziny, kontekst operacji, automatyczna redakcja sekretów/kluczy API, panic hook oraz wygodne przyciski otwierania pliku/folderu logów w *System*.
- **Lokalne rozpoznawanie mowy i AI**:
  - Chmura **Groq Whisper Cloud** (whisper-large-v3-turbo) + opcjonalne **Deepgram Nova-3** / własny serwer OpenAI-compatible; offline **Whisper GGML** (`tiny`, `base`, `base-q5_1`, `small`, `small-q5_1`, `large-v3-turbo-q5`) lub własny serwer STT (`faster-whisper-server` / Speaches / whisper.cpp),
  - Korekta **AI Polish** i głosowa edycja zaznaczenia **`F10`** z **lokalną Ollamą** (auto-wykrywanie modeli), serwerem **OpenAI-compatible** (LM Studio / OpenRouter) lub Groq Cloud,
  - Słownik zamian, komendy głosowe PL/EN oraz wieloliniowe **szablony głosowe (Snippets)** ze zmiennymi `{data}`, `{data_pl}`, `{godzina}`, `{rok}`, `{schowek}`,
  - Offline **transkrypcja plików audio** (WAV, MP3, FLAC, OGG, M4A, AAC, MP4 — czysty Rust `hound` + `symphonia`, bez FFmpeg) z eksportem do `.txt`, `.md` i napisów `.srt`.
- **Wbudowany aktualizator z weryfikacją SHA-256** — obsługuje manifest JSON oraz GitHub Releases API, pobiera instalator w tle z postępem, obowiązkowo weryfikuje kryptograficzną sumę SHA-256 przed instalacją i uruchamia instalator po potwierdzeniu użytkownika.

---

## Budowanie i weryfikacja na Windows

Wymagania do kompilacji ze źródeł: Rust (`rustup` / `cargo` stable MSVC), LLVM/CMake (dla lokalnego `whisper-rs`), opcjonalnie Inno Setup 6 (`ISCC.exe`) do zbudowania instalatora.

```powershell
# Pełny build release + testy + weryfikacja PE/VersionInfo/ikony/single-instance + instalator Inno Setup:
.\build.ps1

# Sam build release i weryfikacja bez Inno Setup:
.\build.ps1 -SkipInstaller
```

Gotowe artefakty:
- `target\release\VoiceTyper.exe` — zoptymalizowany plik wykonywalny z osadzoną ikoną `.ico`, pełnym `VersionInfo` i manifestem DPI `PerMonitorV2`
- `dist\VoiceTyper-Setup.exe` — per-user instalator Windows (Menu Start, opcjonalnie Pulpit, Autostart, pełny deinstalator)
- `dist\SHA256SUMS.txt` oraz `dist\update-manifest.json` — kryptograficzne sumy SHA-256 i manifest aktualizacji

## Licencja

MIT — zobacz [LICENSE](LICENSE).

## Migracja z wersji 1.x (Python, build 85 i starsze)

Stara linia 1.x nie potrafi sama przeskoczyć na 2.x: jej okno „Aktualizacje” domyślnie używa **kanału testowego**, w którym najnowsze wydanie to `build 82`, a szybkie aktualizacje pobierały pliki `.py` z gałęzi `main` (dziś zawiera ona wyłącznie kod Rust). Aby przejść na obecną wersję:

1. W starej aplikacji ustaw **Kanał wydań → Stabilne** i kliknij **„Sprawdź aktualizacje”** — powinno zaproponować `2.3.x` (build 114 lub nowszy).
2. Jeśli nie, pobierz `VoiceTyper-Setup.exe` ze strony projektu albo z najnowszego wydania GitHub i uruchom instalator.
3. Odinstaluj starą wersję 1.0.0 (Ustawienia → Aplikacje → VoiceTyper), aby dwie kopie nie walczyły o `F9`. Konfiguracja ze starej wersji nie jest przenoszona.
