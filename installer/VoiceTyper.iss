#define AppName "VoiceTyper"
#define AppVersion "1.0.0"
#define AppPublisher "VoiceTyper"

[Setup]
AppId={{A7C231D8-96CE-4E57-8D14-7C0C39D58711}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher={#AppPublisher}
DefaultDirName={localappdata}\Programs\VoiceTyper
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64
ArchitecturesInstallIn64BitMode=x64
OutputDir=..\dist
OutputBaseFilename=VoiceTyper-Setup
SetupIconFile=..\assets\voicetyper.ico
UninstallDisplayIcon={app}\VoiceTyper.exe
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
Uninstallable=yes

[Languages]
Name: "polish"; MessagesFile: "compiler:Languages\Polish.isl"

[Tasks]
Name: "desktopicon"; Description: "Utwórz skrót na pulpicie"; GroupDescription: "Skróty:"; Flags: unchecked

[Files]
Source: "..\dist\VoiceTyper\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\VoiceTyper"; Filename: "{app}\VoiceTyper.exe"; IconFilename: "{app}\VoiceTyper.exe"
Name: "{autoprograms}\Odinstaluj VoiceTyper"; Filename: "{uninstallexe}"
Name: "{autodesktop}\VoiceTyper"; Filename: "{app}\VoiceTyper.exe"; Tasks: desktopicon; IconFilename: "{app}\VoiceTyper.exe"

[Run]
Filename: "{app}\VoiceTyper.exe"; Description: "Uruchom VoiceTyper"; Flags: postinstall nowait skipifsilent

[UninstallRun]
Filename: "{sys}\reg.exe"; Parameters: "delete ""HKCU\Software\Microsoft\Windows\CurrentVersion\Run"" /v VoiceTyper /f"; Flags: runhidden; RunOnceId: "RemoveVoiceTyperAutostart"

[Code]
function InitializeSetup(): Boolean;
var
  UninstallString: String;
  UninstallKey: String;
  LegacyConfig: String;
  UserConfig: String;
  ResultCode: Integer;
begin
  Result := True;
  UninstallKey := 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{A7C231D8-96CE-4E57-8D14-7C0C39D58711}_is1';
  if RegQueryStringValue(HKCU, UninstallKey, 'UninstallString', UninstallString) then begin
    UninstallString := RemoveQuotes(UninstallString);
    if FileExists(UninstallString) then begin
      LegacyConfig := AddBackslash(ExtractFileDir(UninstallString)) + 'config.json';
      UserConfig := ExpandConstant('{localappdata}\VoiceTyper\config.json');
      if FileExists(LegacyConfig) and not FileExists(UserConfig) then begin
        if not ForceDirectories(ExtractFileDir(UserConfig)) or not FileCopy(LegacyConfig, UserConfig, False) then begin
          MsgBox('Nie udało się zabezpieczyć zapisanych ustawień. Instalacja została przerwana, aby ich nie utracić.', mbError, MB_OK);
          Result := False;
          Exit;
        end;
      end;
      if not Exec(UninstallString, '/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /SP-', '', SW_HIDE, ewWaitUntilTerminated, ResultCode) or (ResultCode <> 0) then begin
        MsgBox('Nie udało się usunąć poprzedniej wersji VoiceTyper. Zamknij aplikację i spróbuj ponownie.', mbError, MB_OK);
        Result := False;
      end;
    end;
  end;
end;
