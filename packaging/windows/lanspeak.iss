; Instalador de LanSpeak para Windows (Inno Setup 6).
; Lo invoca packaging/build.py con /DAppVersion, /DSourceDir, /DOutputDir e /DIconFile.

#define AppName "LanSpeak"

[Setup]
AppId={{6F1C2A0E-8E7B-4C41-9B0B-1A5E2C3D4F60}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=LanSpeak
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
OutputDir={#OutputDir}
OutputBaseFilename=LanSpeak-{#AppVersion}-windows-x64-setup
SetupIconFile={#IconFile}
UninstallDisplayIcon={app}\LanSpeak.exe
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; Hace falta administrador para la regla del cortafuegos
PrivilegesRequired=admin
CloseApplications=yes

[Languages]
Name: "es"; MessagesFile: "compiler:Languages\Spanish.isl"
Name: "en"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\LanSpeak.exe"
Name: "{group}\{cm:UninstallProgram,{#AppName}}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\LanSpeak.exe"; Tasks: desktopicon

[Run]
; Permitir conexiones entrantes (TCP/UDP) solo desde la red local, en cualquier perfil de red:
; sin esto Windows bloquea a los colegas cuando la red está marcada como "Pública".
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall delete rule name=""{#AppName}"""; Flags: runhidden; StatusMsg: "Configurando el cortafuegos…"
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall add rule name=""{#AppName}"" dir=in action=allow program=""{app}\LanSpeak.exe"" enable=yes profile=any remoteip=localsubnet"; Flags: runhidden
Filename: "{app}\LanSpeak.exe"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent
; Actualización desde la app (/SILENT): volver a abrirla sola, como el usuario normal (no administrador)
Filename: "{app}\LanSpeak.exe"; Flags: nowait runasoriginaluser; Check: WizardSilent

[UninstallRun]
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall delete rule name=""{#AppName}"""; Flags: runhidden; RunOnceId: "fw"
