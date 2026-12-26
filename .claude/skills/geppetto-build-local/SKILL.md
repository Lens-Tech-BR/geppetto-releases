---
name: geppetto-build-local
description: Protocolo obrigatório de build local pós-demanda do Geppetto Desktop (packaging/build.py) para macOS (dist/Geppetto.app) e Windows (dist/Geppetto/Geppetto.exe), incluindo delegação pelo orquestrador e cuidado com instâncias abertas.
---

# Build Local Pós-Demanda do Geppetto

Etapa **obrigatória** ao final de toda demanda que altere código do aplicativo (`geppetto_app/`, `core/`, `ui/` ou `packaging/`), executada imediatamente após a validação pela `geppetto-suite-verde`.

## 1. Regra do Orquestrador

- Em modo Orquestrador, **nunca** execute `packaging/build.py` diretamente.
- Delegue a geração do executável local via `spawn_agents` (preferencialmente para o subagente `geppetto-packager`), garantindo que o usuário receba o binário compilado e validado pronto para testar.

## 2. Comandos por Plataforma

### macOS
```bash
rtk proxy .venv/bin/python packaging/build.py
```
O script executa automaticamente:
1. Compilação da interface Vite (`ui/dist`).
2. Empacotamento via PyInstaller (`packaging/geppetto.spec`).
3. Validação via `validate_app_bundle` (`Contents/MacOS/Geppetto`, `geppetto-helper`, `Info.plist`, `ui/index.html`).
4. Assinatura ad-hoc com `codesign`.
5. Geração de `dist/Geppetto.app` e `dist/SHA256SUMS-macos.txt`.

> **Cuidado com instância aberta em `/Applications/Geppetto.app`:**
> Se a sessão atual estiver rodando dentro de `/Applications/Geppetto.app`, **NÃO** sobrescreva `/Applications/Geppetto.app` com o processo em execução. Deixe `dist/Geppetto.app` pronto e informe ao usuário tanto o comando para abrir a versão recém-compilada quanto o comando para atualizar `/Applications` após fechar a janela:
> ```bash
> open dist/Geppetto.app
> # Ou, após fechar o app instalado:
> rm -rf /Applications/Geppetto.app && ditto dist/Geppetto.app /Applications/Geppetto.app && xattr -dr com.apple.quarantine /Applications/Geppetto.app
> ```

### Windows
```powershell
rtk proxy .venv\Scripts\python packaging/build.py
```
*(Ou `python packaging/build.py` caso o ambiente virtual esteja ativo.)*

O script gera e valida via `validate_bundle`:
- `dist/Geppetto/Geppetto.exe` e `dist/Geppetto/geppetto-helper.exe`.
- Presença obrigatória de `winpty.dll`, `conpty.dll`, `OpenConsole.exe` e ausência de `winpty-agent.exe`.

> **Cuidado com instância aberta no Windows:**
> Se `dist\Geppetto\Geppetto.exe` estiver em execução direta no momento do build, avise o usuário para fechar o executável antes de rodar ou substituir a pasta `dist\Geppetto\`.

## 3. Build Local Pós-Demanda vs. Deploy/Release

| Tipo | Comando | Saída | Quando usar |
|---|---|---|---|
| **Build Local Pós-Demanda** | `packaging/build.py` (sem `--installer`) | `dist/Geppetto.app` ou `dist/Geppetto/Geppetto.exe` | Ao final de qualquer demanda de código para teste local rápido |
| **Deploy / Release** | `packaging/build.py --installer` (+ fluxo `docs/RELEASE.md`) | `.dmg` (macOS) / Inno Setup `.exe` (Windows) | Apenas em releases oficiais ou quando solicitado explicitamente |
