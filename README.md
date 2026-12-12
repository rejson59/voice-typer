# VoiceTyper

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

Przy uruchamianiu z Pythona pierwszy start pobiera model `tiny` do cache Faster-Whisper i ładuje go asynchronicznie w tle; pobranie wymaga internetu, a kolejne starty korzystają z kopii lokalnej. Instalator z sekcji poniżej zawiera model `tiny` i działa offline. W ustawieniach można wybrać `tiny`, `base`, `small` albo opcjonalny `large-v3-turbo`. `small` i `large-v3-turbo` wymagają dodatkowego pobrania; Turbo jest dużo większy, zużywa więcej pamięci i przed załadowaniem wyświetla ostrzeżenie, gdy wolnego RAM-u jest mało. Domyślne `tiny` jest najszybsze na słabszym komputerze.

Po uruchomieniu aplikacja pozostaje w zasobniku systemowym. Kliknij ikonę, aby otworzyć przeprojektowane ustawienia z czytelnymi zakładkami i sekcjami. Domyślnie przytrzymaj **F9**, mów i puść klawisz — tekst zostanie rozpoznany i wklejony do aktywnego pola. Naciśnij **Esc**, aby porzucić bieżące nagranie. W trybie przełączania naciśnięcie klawisza rozpoczyna, a kolejne kończy dyktowanie. Pigułkę można przeciągnąć; pozycja zapisuje się automatycznie.

## Funkcje

- PL / EN / automatyczne wykrywanie języka; wybór modelu `tiny`, `base`, `small` lub dużego wielojęzycznego `large-v3-turbo`.
- Test mikrofonu, odświeżanie urządzeń, automatyczny powrót do domyślnego mikrofonu, wzmocnienie i prosty filtr ciszy; pozycjonowanie pigułki korzysta z caret Win32 lub UI Automation dla edytorów przeglądarkowych.
- Opcjonalny podgląd częściowego rozpoznania, korekta tekstu przed wklejeniem, format zwykły / lista / kod oraz szybkie cofnięcie ostatniego wklejenia.
- Prywatny słownik zamian i profile formatowania przypisane do aktywnej aplikacji; wybrany język jest zawsze stosowany globalnie i nie może zostać po cichu nadpisany profilem.
- Historia z wyszukiwaniem, usuwaniem wpisów, limitem przechowywania i opcjonalnym szyfrowaniem Windows DPAPI; można też całkowicie wyłączyć zapisywanie historii.
- Lokalny tryb porównania modeli: nagrywa jedną krótką próbkę w pamięci, porównuje czas i WER dla wybranych modeli oraz kopiuje raport bez audio; raport może opcjonalnie zawierać transkrypcje.
- Eksport raportu diagnostycznego bez treści dyktowań oraz automatyczne (po starcie) i ręczne sprawdzanie kanału stabilnego/testowego. Po potwierdzeniu aplikacja pobiera instalator, weryfikuje SHA-256, zamyka się, aktualizuje i uruchamia ponownie.
- Przy pierwszym uruchomieniu otwierają się ustawienia z testem mikrofonu. Sterowanie w mini-oknie jest ikonowe, a opisy pojawiają się po najechaniu kursorem.

## Samodzielny plik EXE

Kompilację wykonuj na 64-bitowym Windows z Pythonem 3.11, launcherem `py` i Inno Setup 6. W katalogu projektu uruchom w PowerShell:

```powershell
.\build.ps1
```

albo kliknij/uruchom `build.bat`. Skrypt tworzy osobne środowisko `.build-venv`, instaluje zależności kompilacyjne, próbuje pobrać publiczne wagi Faster-Whisper `tiny`, buduje EXE przez PyInstaller, a następnie instalator przez Inno Setup. Wynikiem jest **`dist\VoiceTyper-Setup.exe`** (zalecany — instalacja, wpis w menu Start i opcjonalny skrót pulpitu) oraz folder **`dist\VoiceTyper`** (wersja przenośna z plikami aplikacji i DLL-ami obok EXE). Instalator działa per-user, bez uprawnień administratora. Oba pliki zawierają Python i zależności — na komputerze docelowym nie trzeba instalować Pythona ani pakietów. Jeśli model tiny udało się pobrać na maszynie budującej, jest dołączony i działa offline; w przeciwnym razie aplikacja pobiera go automatycznie przy pierwszym uruchomieniu (wymagany wtedy internet).

`VoiceTyper.spec` zbiera dynamiczne moduły Faster-Whisper/CTranslate2, PyAV, PortAudio i backendy klawiatury Windows; hooki PyInstallera dołączają pluginy Qt. Inno tworzy skrót **VoiceTyper** w menu Start; po instalacji możesz uruchomić aplikację także z tego skrótu, a właściwy proces działa dyskretnie w zasobniku. Model, ikona i pozostałe artefakty budowania są generowane lokalnie i pomijane przez Git. `build.ps1` generuje również `dist\SHA256SUMS.txt`. Można uruchomić go ponownie, aby przebudować oba pliki. Wybór innego modelu niż dołączone `tiny` może wymagać pobrania dodatkowych wag.

Przed zastąpieniem poprzedniej instalacji Setup kopiuje stary `config.json` do katalogu danych użytkownika i dopiero potem odinstalowuje poprzednią wersję. Test Windows sprawdza też, czy przykładowe zapisane ustawienia przetrwają taki upgrade. Jednocześnie może działać tylko jeden proces VoiceTyper, aby dwa nasłuchy skrótu nie powodowały podwójnego wklejania.

Workflow `.github/workflows/build-windows.yml` buduje instalator na Windows: wydania z gałęzi roboczej są testowe, a build z `main` jest stabilny. Publikuje bezpośrednio `VoiceTyper-Setup.exe` — bez ZIP-a. Test Windows sprawdza instalację, skrót Start, uruchomienie GUI, jedną inferencję w dołączonym modelu oraz odinstalowanie; nie zastępuje to testu na rzeczywistym mikrofonie. Po skonfigurowaniu sekretów `WINDOWS_CERT_PFX_BASE64` i `WINDOWS_CERT_PASSWORD` workflow podpisuje EXE i instalator oraz buduje i publikuje dodatkowy MSIX. Bez certyfikatu MSIX jest pomijany, a pliki EXE pozostają niepodpisane i Windows może pokazać ostrzeżenie SmartScreen.

## Konfiguracja

`config.json` dla wersji zainstalowanej znajduje się w `%LOCALAPPDATA%\VoiceTyper\config.json`, niezależnie od katalogu instalacji; dzięki temu nie znika przy aktualizacji. Przy pierwszym uruchomieniu po aktualizacji stara konfiguracja obok EXE jest automatycznie kopiowana, jeśli instalator jej wcześniej nie przeniósł. Wersja developerska zapisuje konfigurację obok `main.py`. Plik zawiera skrót, tryb, język, nazwę mikrofonu, rozmiar modelu, przełącznik autostartu i ostatnie 20 rozpoznań. Ustawienia z interfejsu zapisują się natychmiast. Można usunąć plik, aby wrócić do wartości domyślnych.

Wybór „Domyślny” korzysta z bieżącego wejściowego urządzenia Windows. Inny mikrofon jest zapisywany po nazwie, a nie po indeksie urządzenia. Autostart działa tylko dla bieżącego konta Windows (klucz `HKCU`, bez uprawnień administratora). Aplikacja jest bezgłośna.

## Wstawianie tekstu

Tekst jest wklejany przez systemowy schowek Unicode oraz `Ctrl+V`, więc działają polskie znaki i nowe linie. Poprzednia tekstowa zawartość schowka jest przywracana po krótkiej chwili, o ile użytkownik nie zmienił jej w międzyczasie. Jak w innych aplikacjach desktopowych, Windows może ograniczyć wklejanie między procesami o wyższym poziomie uprawnień (np. do aplikacji uruchomionej jako administrator); w takim przypadku uruchom VoiceTyper na tym samym poziomie uprawnień.

## Pliki

- `main.py` — punkt startowy, proces aplikacji działa bez okna głównego.
- `build.ps1` / `build.bat` / `VoiceTyper.spec` — kompilacja EXE i instalatora.
- `installer/VoiceTyper.iss` — instalator per-user z wpisem w menu Start.
- `tools/create_icon.py` — generowanie ikon zasobnika, EXE i instalatora.
- `tools/build_msix.py` — staging MSIX dla Windows (publikacja wyłącznie po podpisaniu certyfikatem).
- `build-requirements.txt` — narzędzia kompilacyjne, w tym PyInstaller i Pillow.
- `voicetyper/stt.py` — niezależny lokalny silnik Faster-Whisper CPU/int8.
- `voicetyper/audio.py` — przechwytywanie mikrofonu i poziom sygnału.
- `voicetyper/hotkeys.py` — globalny skrót i Escape.
- `voicetyper/clipboard.py` — wklejanie Unicode z zachowaniem tekstowej zawartości schowka.
- `voicetyper/ui.py` — ikona zasobnika, animowana pigułka, ustawienia i historia.
