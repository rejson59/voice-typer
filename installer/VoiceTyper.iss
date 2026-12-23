; VoiceTyper Windows Installer (Inno Setup 6)
; All product metadata is injected from product.json by build.ps1 (Single Source of Truth).

#ifndef AppName
  #define AppName "VoiceTyper"
#endif
#ifndef AppIdValue
  #define AppIdValue "{{B7E4A6F1-92D3-4F58-A12C-8E4B7C3D9F01}"
#endif
#ifndef AppVersion
  #define AppVersion "2.0.0"
#endif
#ifndef AppPublisher
  #define AppPublisher "rejson59"
#endif
#ifndef AppCopyright
  #define AppCopyright "Copyright (c) 2026 rejson59"
#endif
#ifndef AppUrl
  #define AppUrl "https://rejson59.github.io/voice-typer/"
#endif
#ifndef AppExeName
  #define AppExeName "VoiceTyper.exe"
#endif
#ifndef AppShortcutName
  #define AppShortcutName "VoiceTyper"
#endif
#ifndef AppUninstallName
  #define AppUninstallName "VoiceTyper"
#endif
#ifndef AppDataDirName
  #define AppDataDirName "VoiceTyper"
#endif
#ifndef OutputBaseName
  #define OutputBaseName "VoiceTyper-Setup"
#endif
#ifndef ExeSourcePath
  #define ExeSourcePath "..\target\release\VoiceTyper.exe"
#endif
#ifndef IconSourcePath
  #define IconSourcePath "..\assets\voicetyper.ico"
#endif
; Vulkan loader bundled with GPU builds: machines without a graphics driver installed may not have
; vulkan-1.dll system-wide, and the exe links against it. Redistributable per the LunarG SDK license.
#ifndef VulkanLoaderPath
  #define VulkanLoaderPath ""
#endif

[Setup]
AppId={#AppIdValue}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
AppCopyright={#AppCopyright}
AppPublisherURL={#AppUrl}
AppSupportURL={#AppUrl}
AppUpdatesURL={#AppUrl}
DefaultDirName={localappdata}\Programs\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\dist
OutputBaseFilename={#OutputBaseName}
SetupIconFile={#IconSourcePath}
UninstallDisplayIcon={app}\{#AppExeName}
UninstallDisplayName={#AppUninstallName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
CloseApplicationsFilter={#AppExeName}
RestartApplications=yes
ChangesEnvironment=no

[Languages]
Name: "polish"; MessagesFile: "compiler:Languages\Polish.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked
Name: "autostart"; Description: "Uruchamiaj {#AppName} automatycznie po zalogowaniu do Windows"; GroupDescription: "Autostart:"; Flags: unchecked

[Files]
Source: "{#ExeSourcePath}"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#IconSourcePath}"; DestDir: "{app}\assets"; Flags: ignoreversion
#if VulkanLoaderPath != ""
Source: "{#VulkanLoaderPath}"; DestDir: "{app}"; Flags: ignoreversion
#endif

[Icons]
Name: "{autoprograms}\{#AppShortcutName}"; Filename: "{app}\{#AppExeName}"; IconFilename: "{app}\{#AppExeName}"; WorkingDir: "{app}"
Name: "{autodesktop}\{#AppShortcutName}"; Filename: "{app}\{#AppExeName}"; IconFilename: "{app}\{#AppExeName}"; WorkingDir: "{app}"; Tasks: desktopicon

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "{#AppName}"; ValueData: """{app}\{#AppExeName}"" --minimized"; Flags: uninsdeletevalue; Tasks: autostart

[Run]
Filename: "{app}\{#AppExeName}"; Description: "Uruchom {#AppName} teraz"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: filesandordirs; Name: "{app}\assets"

[Code]
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  DataDir: String;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    DataDir := ExpandConstant('{localappdata}\{#AppDataDirName}');
    if DirExists(DataDir) then
    begin
      if MsgBox('Czy usunąć również zapisane ustawienia, historię i pobrane modele z folderu ' + DataDir + '?', mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
      begin
        DelTree(DataDir, True, True, True);
      end;
    end;
  end;
end;
