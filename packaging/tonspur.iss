; Installer of Tonspur (Inno Setup 6). Built by build.ps1:
;
;     ISCC /DAppVersion=1.1.0 packaging\tonspur.iss
;
; Packs dist\Tonspur (the PyInstaller build) into dist\Tonspur-<version>-Setup.exe.
; Installs for the current user only, without administrator rights.
;
; /DUpdateTest builds build\update-test\Tonspur-UpdateTest.exe for
; packaging\update_test.py: the same installer under another AppId, without uninstaller
; and without shortcuts, so that trying it out never touches a real installation.

#ifndef AppVersion
  #error AppVersion is missing: ISCC /DAppVersion=1.1.0 packaging\tonspur.iss
#endif

#define AppName "Tonspur"
#define GuiExe "tonspur-gui.exe"

[Setup]
#ifndef UpdateTest
; Identifies Tonspur for updates and the uninstaller; never change it.
AppId={{3231F48A-7E1B-4B5B-B8FA-FCFC3142EF5B}
#else
AppId={{9C4D2E71-5A3B-4F08-9E6D-2B7A1C5F8E30}
Uninstallable=no
#endif
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppName}
VersionInfoVersion={#AppVersion}
VersionInfoDescription={#AppName} Setup
; Per user: {autopf} is %LOCALAPPDATA%\Programs, no elevation is asked for.
PrivilegesRequired=lowest
DefaultDirName={autopf}\{#AppName}
DisableProgramGroupPage=yes
DisableWelcomePage=no
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
SetupIconFile=tonspur.ico
UninstallDisplayIcon={app}\{#GuiExe}
UninstallDisplayName={#AppName}
WizardStyle=modern
#ifndef UpdateTest
OutputDir=..\dist
OutputBaseFilename=Tonspur-{#AppVersion}-Setup
#else
OutputDir=..\build\update-test
OutputBaseFilename=Tonspur-UpdateTest
#endif
; ffmpeg.exe and ffprobe.exe are largely the same code: with a dictionary that spans
; both, the second one costs next to nothing.
#ifdef Fast
; For trying out the installer itself: built in seconds, but almost twice the size.
Compression=lzma2/fast
#else
Compression=lzma2/ultra64
SolidCompression=yes
LZMADictionarySize=262144
LZMAUseSeparateProcess=yes
#endif
; The PATH option changes the environment of the user.
ChangesEnvironment=yes
; Setup and uninstaller speak the language of Windows: German on a German Windows,
; English everywhere else (the first entry of [Languages]), like the app itself. No
; dialog asks for it, and an update does not keep the language of the version it
; replaces (1.0.0 only knew German). /LANG=english or /LANG=german forces one.
ShowLanguageDialog=no
UsePreviousLanguage=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "german"; MessagesFile: "compiler:Languages\German.isl"

[CustomMessages]
english.DesktopIcon=Create a desktop shortcut
german.DesktopIcon=Desktop-Verknüpfung erstellen
english.AddToPath=Add the command line “tonspur” to PATH
german.AddToPath=Kommandozeile „tonspur“ zum PATH hinzufügen
english.Launch=Start {#AppName}
german.Launch={#AppName} starten

[Tasks]
Name: "desktopicon"; Description: "{cm:DesktopIcon}"; Flags: unchecked
Name: "addtopath"; Description: "{cm:AddToPath}"; Flags: unchecked

[InstallDelete]
; An update only overwrites the files the new version brings; files of the old version
; that are gone would stay. A left-over tonspur-1.0.0.dist-info made 1.1.0 report
; "1.0.0" (importlib.metadata takes the first match). So the bundle and the licenses of
; the old version go first, but only in a folder that holds a Tonspur installation.
Type: filesandordirs; Name: "{app}\_internal"; Check: IsTonspurFolder
Type: filesandordirs; Name: "{app}\licenses"; Check: IsTonspurFolder

[Files]
Source: "..\dist\Tonspur\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "licenses\*"; DestDir: "{app}\licenses"; Flags: ignoreversion
; The license of Tonspur itself (GPL-3.0-or-later), the LICENSE file of the repository.
Source: "..\LICENSE"; DestDir: "{app}\licenses"; DestName: "Tonspur-LICENSE.txt"; Flags: ignoreversion

#ifndef UpdateTest
[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#GuiExe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#GuiExe}"; Tasks: desktopicon
#endif

[Run]
Filename: "{app}\{#GuiExe}"; Description: "{cm:Launch}"; Flags: nowait postinstall skipifsilent

; Nothing here touches the settings of the user (QSettings, registry key
; HKCU\Software\Tonspur): they survive updates and the uninstaller.

[Code]
const
  EnvironmentKey = 'Environment';

var
  TonspurFolderKnown, TonspurFolder: Boolean;

{ True if the target folder holds an installation of Tonspur: its program and its own
  package inside _internal. Guards [InstallDelete] against a folder chosen by hand
  that belongs to something else. Decided once, before the first entry deletes
  anything: after _internal is gone, the folder would no longer look like Tonspur. }
function IsTonspurFolder: Boolean;
begin
  if not TonspurFolderKnown then
  begin
    TonspurFolder := FileExists(ExpandConstant('{app}\{#GuiExe}'))
      and DirExists(ExpandConstant('{app}\_internal\tonspur'));
    TonspurFolderKnown := True;
  end;
  Result := TonspurFolder;
end;

{ Path without the entries that name Dir. Everything else stays character for
  character, so a PATH that never held Dir comes back unchanged. }
function PathWithout(const Path, Dir: string): string;
var
  Rest, Part: string;
  Split: Integer;
  First, Last: Boolean;
begin
  Result := '';
  Rest := Path;
  First := True;
  Last := False;
  while not Last do
  begin
    Split := Pos(';', Rest);
    if Split = 0 then
    begin
      Part := Rest;
      Last := True;
    end
    else
    begin
      Part := Copy(Rest, 1, Split - 1);
      Rest := Copy(Rest, Split + 1, Length(Rest));
    end;
    if (Part = '') or (CompareText(RemoveBackslashUnlessRoot(Part), Dir) <> 0) then
    begin
      if not First then
        Result := Result + ';';
      Result := Result + Part;
      First := False;
    end;
  end;
end;

{ The PATH of the user (not of the machine), with or without the folder of Tonspur.
  Every other entry stays as it is. }
procedure SetOnPath(const Dir: string; Wanted: Boolean);
var
  Path, Changed: string;
begin
  if not RegQueryStringValue(HKEY_CURRENT_USER, EnvironmentKey, 'Path', Path) then
    Path := '';
  Changed := PathWithout(Path, Dir);
  if Wanted then
  begin
    { A PATH that ends with ";" keeps doing so, so that taking the folder out
      again gives back exactly what was there before. }
    if (Changed <> '') and (Changed[Length(Changed)] = ';') then
      Changed := Changed + Dir + ';'
    else if Changed <> '' then
      Changed := Changed + ';' + Dir
    else
      Changed := Dir;
  end;
  if Changed <> Path then
    RegWriteExpandStringValue(HKEY_CURRENT_USER, EnvironmentKey, 'Path', Changed);
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if (CurStep = ssPostInstall) and WizardIsTaskSelected('addtopath') then
    SetOnPath(RemoveBackslashUnlessRoot(ExpandConstant('{app}')), True);
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usUninstall then
    SetOnPath(RemoveBackslashUnlessRoot(ExpandConstant('{app}')), False);
end;
