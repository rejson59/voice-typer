# VoiceTyper

**Strona projektu i pobieranie najnowszej wersji:** [rejson59.github.io/voice-typer](https://rejson59.github.io/voice-typer/)

Lekka, działająca w zasobniku Windows aplikacja do dyktowania po polsku lub angielsku. Rozpoznawanie odbywa się lokalnie przez Faster-Whisper na CPU (`tiny`, `int8`); dźwięk nie jest wysyłany do usługi sieciowej ani zapisywany na dysku. Po pierwszym pobraniu wag nie ma limitu czasu ani liczby dyktowań. Projekt nie identyfikuje ani nie blokuje się na konkretnym sprzęcie.

## Uruchomienie (Windows 10/11)

Wymagany Python 3.10–3.12, najlepiej 64-bitowy. W PowerShell, z katalogu projektu:

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
python main.py
```

Przy uruchamianiu z Pythona pierwszy start pobiera model `tiny` do cache Faster-Whisper i ładuje go asynchronicznie w tle; pobranie wymaga internetu, a kolejne starty korzystają z kopii lokalnej. Instalator z sekcji poniżej zawiera model `tiny` i działa offline. W ustawieniach można wybrać **polecany ultra-szybki `parakeet-v3` (NVIDIA Parakeet TDT 0.6B v3 INT8 ONNX — 4–10× szybszy od Whispera na CPU i świetnie radzący sobie po polsku, ~640 MB)** oraz modele Whisper: `tiny`, `base`, `small` i `large-v3-turbo`. Wszystkie modele Whisper używają teraz szybkiego dekodowania `beam 1` bez timestampów i pełnego wykorzystania rdzeni CPU (oraz automatycznego CUDA, gdy zainstalowany jest runtime CUDA 12).

Po uruchomieniu aplikacja pozostaje w zasobniku systemowym. Kliknij ikonę w zasobniku (lub uruchom ponownie skrót VoiceTyper), aby otworzyć ustawienia z zakładkami. Domyślnie przytrzymaj **F9**, mów i puść klawisz — tekst zostanie rozpoznany i wklejony do aktywnego pola. Naciśnij **Esc**, aby porzucić bieżące nagranie (lub anulować zmianę skrótu). W trybie przełączania naciśnięcie klawisza rozpoczyna, a kolejne kończy dyktowanie. Pigułkę można przeciągnąć; pozycja zapisuje się automatycznie.

## Funkcje

- PL / EN / automatyczne wykrywanie języka; wybór ultra-szybkiego modelu offline **`parakeet-v3`** (ONNX INT8, bez 30-sekundowego paddingu, z rozgrzewką silnika, paskiem postępu pobierania i szybkim przełącznikiem 1-klik), opcjonalnego **prawdziwego streamingu WebSocket Deepgram Nova-3 (`~150 ms`)**, chmury **Groq Cloud (`whisper-large-v3-turbo`, ~0,15 s)** (oba klucze szyfrowane w Windows DPAPI) lub modeli Faster-Whisper (`tiny`, `base`, `small`, `large-v3-turbo`).
- **Pisanie na żywo słowo po słowie (jak Gboard, domyślnie włączone)**: słowa pojawiają się bezpośrednio w aktywnym polu tekstowym już w trakcie mówienia przez natywne `SendInput` (`KEYEVENTF_UNICODE`, `<1 ms`, bez dotykania schowka), z **anty-migotaniową stabilizacją `LocalAgreement`**, **zakładką audio 0,22 s + deduplikacją słów na granicy okien** i niemal zerowym czasem oczekiwania po zakończeniu wypowiedzi. Dostępny jest też tryb klasyczny po pauzach (`streaming_chunks` / `live_insert`) oraz auto-stop po ciszy (0,8–4,0 s).
- **Inteligentna korekta AI i głosowa edycja zaznaczonego tekstu (Groq Llama 3.1 8B)**:
  - Opcjonalne oczyszczanie transkrypcji z przerywników („yyy”, „eee”) i autokorekt („we wtorek, nie czekaj, w środę” → „w środę”) z automatycznym rozpoznawaniem kontekstu aktywnej aplikacji (`chat`, `email`, `code`, `document`).
  - Dedykowany skrót edycji AI (domyślnie **F10**): zaznacz tekst w dowolnej aplikacji, przytrzymaj skrót i powiedz polecenie (np. *„przetłumacz na angielski”*, *„skróć do 2 zdań”*, *„napisz bardziej formalnie”*) — VoiceTyper automatycznie odczyta zaznaczenie, prześle do AI i wklei gotowy wynik z przywróceniem schowka.
- **Ergonomia na co dzień**:
  - Skróty wieloklawiszowe (`Ctrl+Shift+Space`, `Alt+F9` itp.) oraz **boczne przyciski myszy (`Mysz X1`, `Mysz X2`, środkowy)** zarówno dla dyktowania, jak i edycji AI.
  - Opcjonalne subtelne sygnały dźwiękowe startu/stopu (syntetyzowane w RAM-ie) oraz **automatyczne przyciszanie muzyki / YouTube (Windows Audio Ducking)** na czas nagrywania z bezpiecznym przywracaniem głośności.
- **Komendy głosowe edycji (PL / EN)** podczas dyktowania: *„usuń ostatnie słowo”* / *„delete last word”*, *„usuń ostatnie zdanie”* / *„delete last sentence”*, *„nowy akapit”* / *„nowa linia”* oraz opcjonalne *„wyślij”* / *„wyślij wiadomość”* (Enter, domyślnie wyłączone dla bezpieczeństwa).
- **Szybkie podmenu w zasobniku i statystyki**:
  - Podmenu zasobnika **„Ostatnie dyktowania”** pozwalające skopiować 5 ostatnich wpisów jednym kliknięciem bez otwierania ustawień.
  - Karta statystyk w zakładce Historia: liczba podyktowanych słów, szacowany zaoszczędzony czas i średnie opóźnienie w milisekundach per model (z możliwością wyzerowania; bez zapisywania treści wypowiedzi).
- Opcjonalny podgląd częściowego rozpoznania, korekta tekstu przed wklejeniem, format zwykły / lista / kod oraz szybkie cofnięcie ostatniego wklejenia.
- Prywatny słownik zamian i profile formatowania przypisane do aktywnej aplikacji; wybrany język jest zawsze stosowany globalnie i nie może zostać po cichu nadpisany profilem.
- Historia z wyszukiwaniem, usuwaniem wpisów, limitem przechowywania i opcjonalnym szyfrowaniem Windows DPAPI; można też całkowicie wyłączyć zapisywanie historii.
- Lokalny tryb porównania modeli: nagrywa jedną krótką próbkę w pamięci, porównuje czas i WER dla wybranych modeli w wybranym języku oraz kopiuje raport bez audio; raport może opcjonalnie zawierać transkrypcje.
- Eksport raportu diagnostycznego bez treści dyktowań oraz hybrydowy system aktualizacji:
  - **Szybkie aktualizacje kodu z `main` (domyślne)**: porównuje hashe Git blob plików w `voicetyper/` z gałęzią `main`, pobiera wyłącznie zmienione pliki `.py` (~kilka–kilkadziesiąt KB) z weryfikacją SHA-1 i kompilacją `py_compile`, zapisuje nakładkę w `%LOCALAPPDATA%\VoiceTyper\code_updates` i restartuje aplikację w ~1–2 s — z automatycznym wycofaniem (auto-rollback), gdyby nowa wersja nie uruchomiła się poprawnie.
  - **Awaryjna / pełna aktualizacja z GitHub Releases (`VoiceTyper-Setup.exe`)**: uruchamia się automatycznie przy zmianie zależności (`requirements.txt`, `main.py`, `VoiceTyper.spec`), problemach z szybką aktualizacją lub na żądanie przyciskiem „Pełny instalator z wydania”; pobiera instalator, weryfikuje SHA-256, aktualizuje i sprząta plik instalatora.
- Przy pierwszym uruchomieniu otwierają się ustawienia z testem mikrofonu.

## Samodzielny plik EXE

Kompilację wykonuj na 64-bitowym Windows z Pythonem 3.11, launcherem `py` i Inno Setup 6. W katalogu projektu uruchom w PowerShell:

```powershell
.\build.ps1
```

albo kliknij/uruchom `build.bat`. Skrypt tworzy osobne środowisko `.build-venv`, instaluje zależności kompilacyjne, próbuje pobrać publiczne wagi Faster-Whisper `tiny`, buduje pakiet EXE przez PyInstaller (`onedir`), a następnie instalator przez Inno Setup. Wynikiem jest **`dist\VoiceTyper-Setup.exe`** (zalecany — instalacja, wpis w menu Start i opcjonalny skrót pulpitu) oraz folder **`dist\VoiceTyper`** (wersja przenośna z plikami aplikacji i DLL-ami obok EXE). Instalator działa per-user, bez uprawnień administratora. Oba artefakty zawierają Python i zależności — na komputerze docelowym nie trzeba instalować Pythona ani pakietów. Jeśli model `tiny` udało się pobrać na maszynie budującej, jest dołączony i działa offline; w przeciwnym razie aplikacja pobiera go automatycznie przy pierwszym uruchomieniu (wymagany wtedy internet).

`VoiceTyper.spec` zbiera dynamiczne moduły Faster-Whisper/CTranslate2, PyAV, PortAudio i backendy klawiatury Windows; hooki PyInstallera dołączają pluginy Qt. `build.ps1` generuje również `dist\SHA256SUMS.txt`. Model, ikona i pozostałe artefakty budowania są generowane lokalnie i pomijane przez Git.

Podczas aktualizacji Setup zabezpiecza stary `config.json` do katalogu danych użytkownika dopiero po zatwierdzeniu instalacji (anulowanie kreatora nie usuwa działającej wersji) i zachowuje wpis autostartu. Jednocześnie może działać tylko jeden proces VoiceTyper; ponowne uruchomienie skrótu przywołuje okno ustawień już działającej instancji.

Workflow `.github/workflows/build-windows.yml` uruchamia lint (`ruff`) i testy jednostkowe na Linuxie i Windowsie (również na Pull Requestach), a przy wypchnięciu gałęzi buduje instalator i publikuje `VoiceTyper-Setup.exe` wraz z `SHA256SUMS.txt` (wydania z gałęzi roboczych są testowe, z `main` — stabilne). Po skonfigurowaniu sekretów GitHub Actions `WINDOWS_CERT_PFX_BASE64` (certyfikat `.pfx` zakodowany w base64) i `WINDOWS_CERT_PASSWORD` workflow podpisuje EXE i instalator oraz pakuje i publikuje podpisany MSIX. Bez certyfikatu MSIX jest pomijany, a pliki EXE pozostają niepodpisane i Windows może pokazać ostrzeżenie SmartScreen.

## Konfiguracja

`config.json` dla wersji zainstalowanej znajduje się w `%LOCALAPPDATA%\VoiceTyper\config.json`, niezależnie od katalogu instalacji; dzięki temu nie znika przy aktualizacji. Przy pierwszym uruchomieniu po aktualizacji stara konfiguracja obok EXE jest automatycznie kopiowana, jeśli instalator jej wcześniej nie przeniósł. Wersja developerska zapisuje konfigurację obok `main.py`. Plik zawiera skrót, tryb, język, nazwę mikrofonu, rozmiar modelu, przełącznik autostartu, kanał aktualizacji i ostatnie 20 rozpoznań. Można usunąć plik, aby wrócić do wartości domyślnych.

Wybór „Domyślny (systemowy)” korzysta z bieżącego wejściowego urządzenia Windows. Inny mikrofon jest zapisywany po nazwie, a nie po indeksie urządzenia. Autostart działa tylko dla bieżącego konta Windows (klucz `HKCU`, bez uprawnień administratora). Aplikacja jest bezgłośna.

## Wstawianie tekstu

Tekst jest wklejany przez systemowy schowek Unicode oraz `Ctrl+V` wysyłane przez Win32 `SendInput`, więc działają polskie znaki i nowe linie. Poprzednia zawartość schowka (tekst, obrazy `CF_DIB` oraz lista skopiowanych plików `CF_HDROP`) jest przywracana po krótkiej chwili, o ile użytkownik nie zmienił jej w międzyczasie. Jak w innych aplikacjach desktopowych, Windows może ograniczyć wklejanie między procesami o wyższym poziomie uprawnień (np. do aplikacji uruchomionej jako administrator); w takim przypadku uruchom VoiceTyper na tym samym poziomie uprawnień.

## Testy i narzędzia developerskie

Uruchamianie testów i lintera lokalnie:

```powershell
python -m unittest discover -s tests -v
ruff check .
```

Konfiguracja lintera znajduje się w `pyproject.toml`.

## Pliki

- `main.py` — punkt startowy, blokada pojedynczej instancji (mutex + przywołanie okna ustawień) i tryby smoke-testów.
- `pyproject.toml` — metadane projektu i konfiguracja `ruff`.
- `build.ps1` / `build.bat` / `VoiceTyper.spec` — kompilacja pakietu `onedir` EXE i instalatora.
- `installer/VoiceTyper.iss` — instalator per-user Inno Setup z wpisem w menu Start i migracją ustawień.
- `tools/create_icon.py` — generowanie ikon zasobnika, EXE i instalatora oraz `build_info.json`.
- `tools/build_msix.py` — staging pełnego pakietu `onedir` jako MSIX dla Windows (publikacja po podpisaniu).
- `requirements.txt` / `build-requirements.txt` — zależności uruchomieniowe i kompilacyjne.
- `voicetyper/app.py` — główna orkiestracja: zasobnik, maszyna stanów, audio, modele, benchmark i aktualizacje.
- `voicetyper/ui.py` — ikona zasobnika, animowana pigułka, ustawienia, podgląd i okno benchmarku.
- `voicetyper/config.py` — trwałe ustawienia, migracja konfiguracji, retencja i szyfrowanie historii DPAPI.
- `voicetyper/stt.py` — lokalny silnik mowy (`parakeet-v3` ONNX INT8, Faster-Whisper CPU/CUDA, warm-up) oraz integracja opcjonalnych trybów chmurowych (Groq + Deepgram Nova-3).
- `voicetyper/live_typing.py` — ciągłe pisanie na żywo słowo po słowie (`RealtimeLiveSession`, `LocalAgreementStabilizer`, zakładka 0,22 s + deduplikacja na granicach, `<1 ms` Win32 `SendInput` `KEYEVENTF_UNICODE` diff).
- `voicetyper/deepgram_stream.py` — bez-zależnościowy klient WebSocket RFC 6455 do strumieniowania na żywo Deepgram Nova-3 (`~150 ms`).
- `voicetyper/cloud_stt.py` — opcjonalny klient HTTPS dla Groq (`whisper-large-v3-turbo`) oraz fallback HTTP dla Deepgram Nova-3 (klucze szyfrowane DPAPI).
- `voicetyper/ai_polish.py` — kontekstowa korekta AI (usuwanie przerywników i autokorekt) oraz głosowe przepisywanie zaznaczonego tekstu przez Groq Llama 3.1 8B.
- `voicetyper/voice_commands.py` — interpreter komend głosowych PL/EN (usuwanie ostatniego słowa/zdania, nowy akapit/linia, opcjonalny Enter).
- `voicetyper/audio_fx.py` — synteza subtelnych dźwięków start/stop w pamięci (WAV + `PlaySoundW`) i bezpieczne ściszanie dźwięku Windows (Core Audio COM `AudioDucker`).
- `voicetyper/stats.py` — prywatna agregacja statystyk dyktowania (słowa, zaoszczędzony czas, średnie opóźnienie per model).
- `voicetyper/streaming.py` — dzielenie mowy na fragmenty po pauzach (VAD chunking), detekcja ciszy (auto-stop) i kolejka rozpoznawania w tle.
- `voicetyper/audio.py` — przechwytywanie mikrofonu w RAM-ie, bramka szumów i poziom sygnału.
- `voicetyper/hotkeys.py` — globalne skróty wieloklawiszowe i boczne przyciski myszy (`X1`/`X2`), osobny skrót edycji AI, przechwytywanie i `Esc`.
- `voicetyper/clipboard.py` — wklejanie Unicode (`SendInput`) i odczyt zaznaczenia (`Ctrl+C`) z pełnym zachowaniem zawartości schowka.
- `voicetyper/postprocess.py` — czyszczenie transkrypcji, interpunkcja mówiona, słownik i formatowanie.
- `voicetyper/targeting.py` — wyznaczanie pozycji pola tekstowego (UIA) i przeliczanie współrzędnych High-DPI.
- `voicetyper/benchmark.py` — obliczanie WER (z normalizacją liczb) i formatowanie raportu benchmarku.
- `voicetyper/code_sync.py` — szybkie aktualizacje delty plików `voicetyper/*.py` z gałęzi `main` (weryfikacja Git blob SHA-1, `py_compile`, bezpieczne nakładki i auto-rollback).
- `voicetyper/updater.py` — wybór najnowszego wydania, bezpieczne pobieranie instalatora z weryfikacją SHA-256, przekazanie do instalatora oraz szybki restart aplikacji.
- `tests/` — testy jednostkowe wszystkich modułów logiki i narzędzi budowania.

## Licencja

Projekt udostępniany na licencji [MIT](LICENSE).
