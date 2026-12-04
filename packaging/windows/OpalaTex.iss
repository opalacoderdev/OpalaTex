; =========================================================
; OpalaTex Community Windows installer (Inno Setup 6)
;
; Packages the PyInstaller build (dist\OpalaTex) into a per-user setup program,
; OpalaTex-windows-x64-setup.exe. It does what install.ps1 does for a direct
; installation (Start-menu and Desktop shortcuts, the user PATH entry, an
; Installed-apps entry) and is also the installer the winget manifest points
; to. See PROJECT_DESIGN.md section 2.3.1.
;
; Build (AppVersion is required; SourceDir defaults to dist\OpalaTex):
;   ISCC.exe /DAppVersion=0.2.53 packaging\windows\OpalaTex.iss
; =========================================================

#ifndef AppVersion
  #error Pass the release version: ISCC.exe /DAppVersion=X.Y.Z packaging\windows\OpalaTex.iss
#endif

#ifndef SourceDir
  #define SourceDir "..\..\dist\OpalaTex"
#endif

#ifndef OutputDir
  #define OutputDir "..\..\dist"
#endif

#define AppName "OpalaTex"
#define AppExeName "OpalaTex.exe"
#define AppPublisher "Gilzamir Gomes"
#define AppUrl "https://github.com/opalacoderdev/OpalaTex"

[Setup]
; The AppId identifies the installation across upgrades and is the winget
; ProductCode ("{AppId}_is1"). Never change it.
AppId={{8E4C2B71-5F3A-4D9E-B6A2-1C7F0E93D4A5}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
AppPublisherURL={#AppUrl}
AppSupportURL={#AppUrl}/issues
AppUpdatesURL={#AppUrl}/releases
VersionInfoVersion={#AppVersion}
; Per user, no administrator rights, like install.ps1. The install.ps1 copy
; lives in %LOCALAPPDATA%\OpalaTex; this one uses the per-user Programs folder
; so the two never write into, or uninstall, each other's files.
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=
DefaultDirName={localappdata}\Programs\{#AppName}
DisableDirPage=auto
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir={#OutputDir}
OutputBaseFilename=OpalaTex-windows-x64-setup
SetupIconFile=..\..\AppIcons\OpalaTex.ico
UninstallDisplayIcon={app}\{#AppExeName}
UninstallDisplayName={#AppName}
WizardStyle=modern
Compression=lzma2
SolidCompression=yes
LZMAUseSeparateProcess=yes
LZMANumBlockThreads=4
; Close a running OpalaTex (and the tectonic, pandoc and winpty-agent it starts)
; before replacing files: extracting over locked executables would otherwise
; leave a mix of old and new files behind.
CloseApplications=yes
RestartApplications=no
; Adding or removing the PATH entry broadcasts WM_SETTINGCHANGE.
ChangesEnvironment=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "brazilianportuguese"; MessagesFile: "compiler:Languages\BrazilianPortuguese.isl"

[CustomMessages]
english.WebView2Missing=Microsoft Edge WebView2 Runtime was not found. The OpalaTex window needs it; without it OpalaTex opens in your web browser instead.%n%nInstall it from https://go.microsoft.com/fwlink/p/?LinkId=2124703 and start OpalaTex again.
brazilianportuguese.WebView2Missing=O Microsoft Edge WebView2 Runtime não foi encontrado. A janela do OpalaTex precisa dele; sem ele, o OpalaTex abre no seu navegador.%n%nInstale-o a partir de https://go.microsoft.com/fwlink/p/?LinkId=2124703 e abra o OpalaTex novamente.
english.ScriptInstallFound=Another OpalaTex installation, made by install.ps1, was found in %1.%n%nThis setup installs a separate copy and its shortcuts replace the old ones. To keep only one copy, remove the old one afterwards in Settings > Apps > Installed apps (the entry named "OpalaTex" without a version).
brazilianportuguese.ScriptInstallFound=Foi encontrada outra instalação do OpalaTex, feita pelo install.ps1, em %1.%n%nEste instalador instala uma cópia separada, e os atalhos dela substituem os antigos. Para manter só uma cópia, remova a antiga depois em Configurações > Aplicativos > Aplicativos instalados (a entrada "OpalaTex" sem versão).
english.AddToPath=Add the opalatex command to PATH
brazilianportuguese.AddToPath=Adicionar o comando opalatex ao PATH
english.OtherTasks=Other tasks:
brazilianportuguese.OtherTasks=Outras tarefas:
english.AppStillRunning=Programs started from the OpalaTex folder are still running. Close OpalaTex (or sign out and back in) and run the uninstaller again.
brazilianportuguese.AppStillRunning=Programas iniciados a partir da pasta do OpalaTex ainda estão em execução. Feche o OpalaTex (ou saia e entre novamente na sessão) e execute o desinstalador de novo.

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"
Name: "addtopath"; Description: "{cm:AddToPath}"; GroupDescription: "{cm:OtherTasks}"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{userprograms}\{#AppName}"; Filename: "{app}\{#AppExeName}"; WorkingDir: "{app}"; Comment: "OpalaTex: free, open-source AI agent for your projects"
Name: "{userdesktop}\{#AppName}"; Filename: "{app}\{#AppExeName}"; WorkingDir: "{app}"; Comment: "OpalaTex: free, open-source AI agent for your projects"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExeName}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; The application writes caches next to its own files at run time; those are not
; in the installation log. Only the bundle's own subdirectory is swept, never
; {app} itself, so a /DIR= pointed at a shared folder cannot lose other files.
Type: filesandordirs; Name: "{app}\_internal"
Type: dirifempty; Name: "{app}"

[Code]
const
  EnvironmentKey = 'Environment';
  // Owned by this installer, under the key the application already uses for
  // its own settings (opalatex/monitors/service.py). Only this subkey is removed.
  SetupStateKey = 'Software\OpalaTex\Setup';
  ScriptUninstallKey = 'Software\Microsoft\Windows\CurrentVersion\Uninstall\OpalaTex';
  WebView2MinimumVersion = '86.0.622.0';

function NormalizeDir(const Dir: String): String;
begin
  Result := Lowercase(RemoveBackslashUnlessRoot(Trim(Dir)));
end;

// True when Dir is an exact entry of the semicolon-separated Paths. A substring
// test would match an unrelated directory with a similar name.
function PathHasEntry(const Paths, Dir: String): Boolean;
var
  Rest, Entry: String;
  P: Integer;
begin
  Result := False;
  Rest := Paths;
  while Rest <> '' do
  begin
    P := Pos(';', Rest);
    if P = 0 then
    begin
      Entry := Rest;
      Rest := '';
    end else
    begin
      Entry := Copy(Rest, 1, P - 1);
      Delete(Rest, 1, P);
    end;
    if (Trim(Entry) <> '') and (NormalizeDir(Entry) = NormalizeDir(Dir)) then
    begin
      Result := True;
      Exit;
    end;
  end;
end;

function PathWithoutEntry(const Paths, Dir: String): String;
var
  Rest, Entry: String;
  P: Integer;
begin
  Result := '';
  Rest := Paths;
  while Rest <> '' do
  begin
    P := Pos(';', Rest);
    if P = 0 then
    begin
      Entry := Rest;
      Rest := '';
    end else
    begin
      Entry := Copy(Rest, 1, P - 1);
      Delete(Rest, 1, P);
    end;
    if (Trim(Entry) <> '') and (NormalizeDir(Entry) <> NormalizeDir(Dir)) then
    begin
      if Result <> '' then
        Result := Result + ';';
      Result := Result + Entry;
    end;
  end;
end;

procedure AddAppToUserPath;
var
  Paths, AppDir: String;
begin
  AppDir := ExpandConstant('{app}');
  if not RegQueryStringValue(HKCU, EnvironmentKey, 'Path', Paths) then
    Paths := '';
  if PathHasEntry(Paths, AppDir) then
    Exit;
  if Paths <> '' then
    Paths := Paths + ';';
  Paths := Paths + AppDir;
  // REG_EXPAND_SZ, as Windows stores the user Path.
  if RegWriteExpandStringValue(HKCU, EnvironmentKey, 'Path', Paths) then
    // Recorded only when this installer added the entry, and never reset on an
    // upgrade: an entry the user made themselves is not removed on uninstall.
    RegWriteDWordValue(HKCU, SetupStateKey, 'PathAdded', 1);
end;

procedure RemoveAppFromUserPath;
var
  Paths: String;
  Added: Cardinal;
begin
  if not RegQueryDWordValue(HKCU, SetupStateKey, 'PathAdded', Added) or (Added <> 1) then
    Exit;
  if RegQueryStringValue(HKCU, EnvironmentKey, 'Path', Paths) then
    RegWriteExpandStringValue(HKCU, EnvironmentKey, 'Path',
      PathWithoutEntry(Paths, ExpandConstant('{app}')));
end;

// Same registry keys and minimum as install.ps1 and opalatex/windows_webview.py:
// the EdgeUpdate client of the WebView2 runtime or a preview channel, per user
// or per machine, at version 86.0.622.0 or newer.
function WebView2RuntimeInstalled: Boolean;
var
  Clients: array of String;
  Roots: array of Integer;
  I, J: Integer;
  Pv: String;
  Found, Minimum: Int64;
begin
  Result := False;
  Clients := ['{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}',
              '{2CD8A007-E189-409D-A2C8-9AF4EF3C72AA}',
              '{0D50BFEC-CD6A-4F9A-964C-C7416E3ACB10}',
              '{65C35B14-6C1D-4122-AC46-7148CC9D6497}'];
  // HKLM32 is the WOW6432Node view that install.ps1 reads.
  Roots := [HKCU, HKLM32];
  if not StrToVersion(WebView2MinimumVersion, Minimum) then
    Exit;
  for I := 0 to GetArrayLength(Clients) - 1 do
    for J := 0 to GetArrayLength(Roots) - 1 do
      if RegQueryStringValue(Roots[J], 'SOFTWARE\Microsoft\EdgeUpdate\Clients\' + Clients[I], 'pv', Pv) and
         StrToVersion(Pv, Found) and (ComparePackedVersion(Found, Minimum) >= 0) then
      begin
        Result := True;
        Exit;
      end;
end;

function InitializeSetup: Boolean;
var
  ScriptInstallDir: String;
begin
  Result := True;
  if RegQueryStringValue(HKCU, ScriptUninstallKey, 'InstallLocation', ScriptInstallDir) then
  begin
    Log('Found an install.ps1 installation in ' + ScriptInstallDir);
    SuppressibleMsgBox(FmtMessage(CustomMessage('ScriptInstallFound'), [ScriptInstallDir]),
      mbInformation, MB_OK, IDOK);
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then
  begin
    if WizardIsTaskSelected('addtopath') then
      AddAppToUserPath;
    // Told now rather than on first launch. Nothing is installed on the user's
    // behalf: the winget manifest declares the runtime as a dependency instead.
    if not WebView2RuntimeInstalled then
    begin
      Log('Microsoft Edge WebView2 Runtime was not found.');
      SuppressibleMsgBox(CustomMessage('WebView2Missing'), mbInformation, MB_OK, IDOK);
    end;
  end;
end;

function RunHiddenPowerShell(const Command: String): Integer;
begin
  if not Exec(ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe'),
              '-NoProfile -NonInteractive -ExecutionPolicy Bypass -Command "' + Command + '"',
              '', SW_HIDE, ewWaitUntilTerminated, Result) then
    Result := -1;
end;

// A PowerShell single-quoted literal: a path under a user name such as
// O'Brien must not end the string early.
function PsLiteral(const Value: String): String;
begin
  Result := Value;
  StringChangeEx(Result, '''', '''''', True);
  Result := '''' + Result + '''';
end;

function InitializeUninstall: Boolean;
var
  AppPrefix: String;
begin
  // The monitor daemon (`OpalaTex.exe monitors daemon`) and the background turns
  // it starts have no window to close, so they are stopped rather than reported
  // as "still running" -- the same rule as uninstall.ps1.
  RunHiddenPowerShell(
    'Get-CimInstance Win32_Process -Filter ''Name = ''''OpalaTex.exe'''''' -ErrorAction SilentlyContinue | ' +
    'Where-Object { $_.CommandLine -match ''\smonitors\s'' } | ' +
    'ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }');

  // Anything else started from the installation directory (the window, or the
  // tectonic, pandoc and winpty-agent it runs) keeps its files locked. Refuse
  // rather than leave a half-removed installation behind. The first phase of
  // this uninstaller, {app}\unins000.exe, waits for the second phase it started
  // from %TEMP%, so it is running from the directory too and is not counted.
  AppPrefix := AddBackslash(ExpandConstant('{app}'));
  Result := RunHiddenPowerShell(
    'if (Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.Path -and ' +
    '$_.Path.StartsWith(' + PsLiteral(AppPrefix) + ', [StringComparison]::OrdinalIgnoreCase) -and ' +
    '($_.Path -ine ' + PsLiteral(ExpandConstant('{uninstallexe}')) + ') }) { exit 3 }') <> 3;
  if not Result then
  begin
    Log('Uninstall refused: processes are running from ' + AppPrefix);
    SuppressibleMsgBox(CustomMessage('AppStillRunning'), mbError, MB_OK, IDOK);
  end;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usPostUninstall then
  begin
    RemoveAppFromUserPath;
    // The monitor daemon's login entry and notification registrations, as
    // uninstall.ps1 removes them. Global data (~/.opalatex) and every project
    // directory are preserved.
    RegDeleteValue(HKCU, 'Software\Microsoft\Windows\CurrentVersion\Run', 'OpalaTexMonitors');
    RegDeleteKeyIncludingSubkeys(HKCU, 'Software\Classes\opalatex-monitor');
    RegDeleteKeyIncludingSubkeys(HKCU, 'Software\Classes\AppUserModelId\com.opalacoder.OpalaTex');
    RegDeleteKeyIncludingSubkeys(HKCU, 'Software\Microsoft\Windows\CurrentVersion\Notifications\Settings\com.opalacoder.OpalaTex');
    RegDeleteKeyIncludingSubkeys(HKCU, SetupStateKey);
  end;
end;
