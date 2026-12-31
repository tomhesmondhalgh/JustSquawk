; Installer. Per-user, so no administrator prompt.
#define Root ".."

[Setup]
AppId={{6E0B6C1B-7C0E-4C57-9C39-2B5C1D7E9A41}
AppName=JustSquawk
AppVersion=1.0.0
DefaultDirName={autopf}\JustSquawk
DisableProgramGroupPage=yes
DisableDirPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir={#Root}\dist
OutputBaseFilename=JustSquawk-Setup
SetupIconFile=justsquawk.ico
UninstallDisplayIcon={app}\JustSquawk.exe
Compression=lzma2
SolidCompression=yes
; The running app holds this, so Setup can ask for it to be quit first.
AppMutex=JustSquawkRunning

[InstallDelete]
; Nothing of yours is in here - see paths.py. Clears out the previous version.
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "{#Root}\dist\JustSquawk\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Tasks]
Name: startup; Description: "Start JustSquawk when I log in"

[Icons]
Name: "{autoprograms}\JustSquawk"; Filename: "{app}\JustSquawk.exe"
; The same name install_startup.py uses, so it replaces the script version's
; shortcut and the two never both start.
Name: "{userstartup}\JustSquawk"; Filename: "{app}\JustSquawk.exe"; Tasks: startup

[Run]
Filename: "{app}\JustSquawk.exe"; Description: "Start JustSquawk now"; Flags: nowait postinstall skipifsilent

[Code]
{ Someone moving from the script version keeps their settings: its login shortcut
  says which folder it lives in. Only copies, and never over anything. }
procedure CurStepChanged(CurStep: TSetupStep);
var
  Shell, Shortcut: Variant;
  Source, Target: String;
  Names: array of String;
  I: Integer;
begin
  if CurStep <> ssInstall then exit;
  if not FileExists(ExpandConstant('{userstartup}\JustSquawk.lnk')) then exit;
  try
    Shell := CreateOleObject('WScript.Shell');
    Shortcut := Shell.CreateShortcut(ExpandConstant('{userstartup}\JustSquawk.lnk'));
    Source := Shortcut.WorkingDirectory;
  except
    exit;
  end;
  if (Source = '') or not FileExists(Source + '\flow.py') then exit;
  Target := ExpandConstant('{localappdata}\JustSquawk');
  ForceDirectories(Target);
  Names := ['config.json', 'corrections.json', 'dictation_log.jsonl'];
  for I := 0 to GetArrayLength(Names) - 1 do
    if FileExists(Source + '\' + Names[I]) then
      CopyFile(Source + '\' + Names[I], Target + '\' + Names[I], True);
end;
