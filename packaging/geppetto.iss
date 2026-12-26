; Compile com: python packaging/build.py --installer
; Os defines vêm de build.py (metadados em packaging/metadata.py); AppVersion é obrigatório.
; AppId e AppName podem ser sobrescritos (/DAppId=... /DAppName=...) para um teste de fumaça
; isolado. Em produção o AppId "Geppetto.Desktop" NÃO pode mudar: ele liga as atualizações.
#ifndef AppVersion
  #error Defina AppVersion ao compilar com ISCC (use packaging/build.py --installer).
#endif
#ifndef AppId
  #define AppId "Geppetto.Desktop"
#endif
#ifndef AppName
  #define AppName "Geppetto"
#endif
#ifndef AppPublisher
  #define AppPublisher "lenstech.com.br"
#endif
#ifndef AppPublisherUrl
  #define AppPublisherUrl "https://lenstech.com.br"
#endif
#ifndef AppSupportUrl
  #define AppSupportUrl "https://github.com/Lens-Tech-BR/geppetto-releases"
#endif
#ifndef AppDescription
  #define AppDescription "Geppetto - orquestrador de agentes de IA em CLI"
#endif
#ifndef AppCopyright
  #define AppCopyright "Copyright (c) 2026 lenstech.com.br"
#endif
; VersionInfoVersion e VersionInfoProductVersion exigem n.n.n.n numérico (o Inno recusa "0.9.6-beta.3");
; os campos *TextVersion, AppVersion e o nome do instalador aceitam a versão completa. build.py passa
; AppVersionNumeric (x.y.z.0); o padrão abaixo só vale para versão estável x.y.z.
#ifndef AppVersionNumeric
  #define AppVersionNumeric AppVersion + ".0"
#endif

[Setup]
AppId={#AppId}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher={#AppPublisher}
AppPublisherURL={#AppPublisherUrl}
AppSupportURL={#AppSupportUrl}
AppCopyright={#AppCopyright}
VersionInfoVersion={#AppVersionNumeric}
VersionInfoCompany={#AppPublisher}
VersionInfoDescription={#AppDescription}
VersionInfoProductName={#AppName}
VersionInfoProductVersion={#AppVersionNumeric}
VersionInfoTextVersion={#AppVersion}
VersionInfoProductTextVersion={#AppVersion}
VersionInfoCopyright={#AppCopyright}
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
; x64compatible: sem isso, {autopf} em modo admin viraria Program Files (x86).
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; Por usuário por padrão; o diálogo (ou /ALLUSERS e /CURRENTUSER no modo silencioso) permite por máquina.
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog commandline
OutputDir=..\dist
OutputBaseFilename=Geppetto-Setup-{#AppVersion}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
SetupIconFile=geppetto.ico
UninstallDisplayIcon={app}\Geppetto.exe
; force: o Restart Manager lista os apps em uso e, depois da confirmação do usuário, fecha à força um Geppetto.exe que não responde.
CloseApplications=force
; no: não reabre o Geppetto.exe sozinho depois de atualizar (o [Run] já oferece "Abrir Geppetto").
RestartApplications=no
#ifdef Sign
SignTool=geppetto
SignedUninstaller=yes
#endif

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "brazilianportuguese"; MessagesFile: "compiler:Languages\BrazilianPortuguese.isl"

[Files]
Source: "..\dist\Geppetto\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Tasks]
Name: "desktopicon"; Description: "Criar atalho na área de trabalho"; GroupDescription: "Atalhos adicionais:"; Flags: unchecked

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\Geppetto.exe"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\Geppetto.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\Geppetto.exe"; Description: "Abrir Geppetto"; Flags: nowait postinstall skipifsilent
; Update dentro do app: o instalador silencioso reabre o Geppetto quando chamado com /RELAUNCH=1.
Filename: "{app}\Geppetto.exe"; Flags: nowait skipifnotsilent; Check: ShouldRelaunch

[Code]
function ShouldRelaunch: Boolean;
begin
  Result := ExpandConstant('{param:RELAUNCH|0}') = '1';
end;

// Encerra, via WMI (sem PowerShell e sem taskkill por nome), os processos órfãos que rodam da pasta
// de instalação: geppetto-helper.exe, OpenConsole.exe de _internal\winpty etc. Geppetto.exe fica de
// fora: se estiver aberto, o Restart Manager pergunta ao usuário antes de fechar. Os unins*.exe
// também (o desinstalador original roda de {app} enquanto a cópia temporária faz o trabalho).
procedure KillLeftoverProcesses;
var
  Locator, Root, Procs, Proc: Variant;
  Dir, Path: String;
  I, Pid: Integer;
begin
  try
    Dir := Lowercase(AddBackslash(ExpandConstant('{app}')));
    Locator := CreateOleObject('WbemScripting.SWbemLocator');
    Root := Locator.ConnectServer('.', 'root\CIMV2');
    Procs := Root.ExecQuery('SELECT ProcessId, ExecutablePath FROM Win32_Process');
    for I := 0 to Procs.Count - 1 do
    begin
      Proc := Procs.ItemIndex(I);
      if not VarIsNull(Proc) and not VarIsNull(Proc.ExecutablePath) then
      begin
        Path := String(Proc.ExecutablePath);
        Path := Lowercase(Path);
        if (Pos(Dir, Path) = 1) and (ExtractFileName(Path) <> 'geppetto.exe')
           and (Copy(ExtractFileName(Path), 1, 5) <> 'unins') then
        begin
          Pid := Integer(Proc.ProcessId);
          Log('Encerrando processo órfão ' + IntToStr(Pid) + ': ' + Path);
          Proc.Terminate();
        end;
      end;
    end;
    Sleep(500);
  except
    Log('Limpeza de processos órfãos ignorada: ' + GetExceptionMessage);
  end;
end;

// Roda antes da checagem de arquivos em uso do Restart Manager (doc do Inno Setup 6).
function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  KillLeftoverProcesses;
  Result := '';
end;

function InitializeUninstall: Boolean;
begin
  KillLeftoverProcesses;
  Result := True;
end;
