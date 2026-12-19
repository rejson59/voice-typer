#define AppName "VoiceTyper"
#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif
#define AppPublisher "VoiceTyper"

[Setup]
AppId={{A7C231D8-96CE-4E57-8D14-7C0C39D58711}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher={#AppPublisher}
AppMutex=Local\VoiceTyper.Singleton.v1
CloseApplications=yes
RestartApplications=no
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
#ifndef SetupCompression
  #define SetupCompression "lzma2/fast"
#endif
Compression={#SetupCompression}
LZMANumBlockThreads=4
SolidCompression=no
WizardStyle=modern
Uninstallable=yes

[Languages]
Name: "polish"; MessagesFile: "compiler:Languages\Polish.isl"

[Tasks]
Name: "desktopicon"; Description: "Utwórz skrót na pulpicie"; GroupDescription: "Skróty:"; Flags: unchecked

[Files]
Source: "..\dist\VoiceTyper\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\VoiceTyper"; Filename: "{app}\VoiceTyper.exe"; WorkingDir: "{app}"; IconFilename: "{app}\VoiceTyper.exe"; Comment: "Minimalistyczne dyktowanie głosowe dla Windows"
Name: "{autoprograms}\Odinstaluj VoiceTyper"; Filename: "{uninstallexe}"
Name: "{autodesktop}\VoiceTyper"; Filename: "{app}\VoiceTyper.exe"; WorkingDir: "{app}"; Tasks: desktopicon; IconFilename: "{app}\VoiceTyper.exe"; Comment: "Minimalistyczne dyktowanie głosowe dla Windows"

[Run]
Filename: "{app}\VoiceTyper.exe"; Description: "Uruchom VoiceTyper"; Flags: postinstall nowait skipifsilent

[Code]
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  UninstallString: String;
  UninstallKey: String;
  LegacyConfig: String;
  UserConfig: String;
  ResultCode: Integer;
begin
  Result := '';
  UninstallKey := 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{A7C231D8-96CE-4E57-8D14-7C0C39D58711}_is1';
  if RegQueryStringValue(HKCU, UninstallKey, 'UninstallString', UninstallString) then begin
    UninstallString := RemoveQuotes(UninstallString);
    if FileExists(UninstallString) then begin
      LegacyConfig := AddBackslash(ExtractFileDir(UninstallString)) + 'config.json';
      UserConfig := ExpandConstant('{localappdata}\VoiceTyper\config.json');
      if FileExists(LegacyConfig) and not FileExists(UserConfig) then begin
        if not ForceDirectories(ExtractFileDir(UserConfig)) or not FileCopy(LegacyConfig, UserConfig, False) then begin
          Result := 'Nie udało się zabezpieczyć zapisanych ustawień. Instalacja została przerwana, aby ich nie utracić.';
          Exit;
        end;
      end;
      if not Exec(UninstallString, '/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /SP- /UPGRADE=1', '', SW_HIDE, ewWaitUntilTerminated, ResultCode) or (ResultCode <> 0) then begin
        Result := 'Nie udało się usunąć poprzedniej wersji VoiceTyper. Zamknij aplikację i spróbuj ponownie.';
      end;
    end;
  end;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if (CurUninstallStep = usPostUninstall) and (ExpandConstant('{param:UPGRADE|0}') <> '1') then begin
    RegDeleteValue(HKCU, 'Software\Microsoft\Windows\CurrentVersion\Run', 'VoiceTyper');
  end;
end;
