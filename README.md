<p align="center">
  <img src="assets/icon.png" width="96" alt="SessionDesk">
</p>

<h1 align="center">SessionDesk</h1>

<p align="center">
  <b>Acesso remoto por usuário do Windows.</b> Cada sessão tem o próprio ID, senha e permissões.<br>
  Várias pessoas trabalhando no mesmo PC ao mesmo tempo, cada uma no seu usuário, sem limite de horas
  e sem custo mensal.
</p>

<p align="center">
  <a href="https://github.com/AlanKksh/sessiondesk-releases/releases/latest"><b>Baixar a versão mais recente</b></a>
  &nbsp;·&nbsp;
  <a href="#baixar-e-instalar">Como instalar</a>
</p>

---

## Baixar e instalar

| O que baixar | Link | Onde instalar |
|---|---|---|
| **SessionDesk.exe** | [Última versão](https://github.com/AlanKksh/sessiondesk-releases/releases/latest) | Em cada usuário do Windows que vai acessar ou ser acessado |
| **SessionDesk-Servidor.exe** | Não é publicado: só o administrador tem (pasta `dist`, gerado com `scriptsuild_server.ps1`) | Somente no notebook que hospeda, uma única vez |
| **Tailscale** | [tailscale.com/download/windows](https://tailscale.com/download/windows) | Em todos os PCs (notebook e PCs de quem vai acessar) |

Não é preciso baixar o código nem instalar Python ou VS Code: os `.exe` já contêm tudo.
O servidor fica fora do download público de propósito: só o administrador instala.
O passo a passo completo está mais abaixo, em [Instalar no notebook](#instalar-no-notebook-uma-vez)
e [Cada pessoa que vai usar](#cada-pessoa-que-vai-usar).

## O que ele faz

### Um ID por usuário do Windows

No mesmo notebook, cada usuário é acessado de forma independente e simultânea; um não interfere no
outro.

### Segurança de ponta a ponta

Tela, mouse e teclado trafegam criptografados (AES-256-GCM) e a senha de acesso nunca passa pela
rede. Tentativas repetidas de adivinhar senhas são bloqueadas automaticamente.

### Contas controladas pelo administrador

Só quem tem uma conta criada pelo administrador consegue usar o programa, mesmo sabendo o ID. No
primeiro login, cada pessoa cria a própria senha, que nem o administrador conhece.

### Permissões por visitante

O dono da sessão vê quem está conectado (ID, nome e setor) e define para cada pessoa: controle
total, somente visualização ou bloqueio. As permissões continuam valendo nas próximas conexões.

### Mais de uma pessoa na mesma sessão

Várias pessoas podem acompanhar a mesma tela ao mesmo tempo, cada uma com a sua permissão.

### Leve

Envia só as partes da tela que mudaram, mantendo a tela inteira disponível e o controle livre.

### Atualização com um clique

Quando há uma versão nova, aparece um aviso com o botão "Atualizar". Só são aceitas versões
assinadas digitalmente pelo administrador.

### Configurações preservadas

ID, senha, perfil e permissões sobrevivem a reinícios, desligamentos e quedas de energia. O ID só
muda com a senha de troca definida pelo administrador.

### Interface simples

Visual inspirado no AnyDesk, com PCs salvos, favoritos, sessões recentes e perfis.

## Como funciona

```text
 PC da pessoa 1 ──┐                                   ┌── Usuário 1 do notebook
                  ├──►  SessionDesk-Servidor  ◄───────┤
 PC da pessoa 2 ──┘     (no notebook, via Tailscale)  └── Usuário 2 do notebook
```

- `SessionDesk.exe`: o programa. Cada pessoa instala no próprio usuário do Windows; ele acessa e
  também pode ser acessado.
- `SessionDesk-Servidor.exe`: o servidor de contas e o ponto de encontro entre os PCs. Fica **só
  no notebook** e liga junto com o Windows.
- A rede entre os PCs é o **Tailscale**: grátis para uso pessoal, sem cartão, e funciona atrás de
  CGNAT. O servidor só aceita conexões vindas dessa rede, e não enxerga o conteúdo das sessões.

## Instalar no notebook (uma vez)

1. **Tailscale**
   - Baixe em <https://tailscale.com/download/windows>, instale e entre com sua conta Google.
   - No ícone do Tailscale perto do relógio, ative **Preferences > Run unattended**. Assim ele
     conecta mesmo antes de alguém entrar no Windows.
   - Em <https://login.tailscale.com/admin/machines>, abra o menu `...` do notebook e escolha
     **Disable key expiry**. Sem isso, ele desconecta a cada 180 dias.
2. **Servidor**
   - Dê dois cliques em `SessionDesk-Servidor.exe`, aceite a permissão de administrador e escolha
     **1. Instalar**.
   - Crie a sua conta mestre (usuário e senha).
   - Anote o **Servidor** (`100.x.x.x:21116`) que aparece na tela.
3. **Programa**
   - Em cada usuário do Windows que vai ser acessado, dê dois cliques em `SessionDesk.exe`.
     Ele se instala e cria o ícone.
   - Na tela de login, coloque o endereço do servidor e entre com a conta da pessoa.

O servidor e o Tailscale ligam sozinhos junto com o Windows. O servidor é religado se parar.

## Cada pessoa que vai usar

1. Você cria o usuário na aba **Usuários** do SessionDesk (a senha padrão de todos é `Inicial123456`; a pessoa cria a dela no primeiro login).
2. Você dá acesso ao notebook pelo Tailscale. Até 6 pessoas: convide para a sua rede. Mais que
   isso: em <https://login.tailscale.com/admin/machines>, abra `...` do notebook e use **Share**.
3. A pessoa instala o Tailscale e entra com a conta dela.
4. A pessoa instala o `SessionDesk.exe`, entra com usuário e senha padrão e cria a senha dela.

## O ID de cada PC

O ID é criado na instalação e **nunca muda sozinho**: nem ao reiniciar, nem ao trocar a porta,
nem ao reinstalar o programa. Para trocar, a pessoa usa **Configurações > Trocar ID** e digita
a **senha de troca de ID**, que só o administrador define (aba **Usuários**). Enquanto essa senha
não for definida, ninguém consegue trocar o ID.

## Depois que o notebook reinicia

- **Volta sozinho:** Tailscale, servidor e contas.
- **Volta quando o usuário entra no Windows:** o SessionDesk de cada usuário. A tela de um usuário
  só existe enquanto ele está logado. Por isso, depois de reiniciar, alguém precisa entrar
  em cada usuário uma vez (ou configure o login automático do usuário principal).
- **A suspensão na tomada é desativada** pelo instalador do servidor. Na bateria, o Windows ainda
  pode suspender o notebook.

## Fluxo de desenvolvimento

| Branch | Para quê |
|---|---|
| `main` | Versão principal: é a que se instala. Só recebe o que já passou pelos testes. |
| `homolog` | QA: testes intermediários antes de ir para a `main`. |
| `development` | Desenvolvimento: onde as mudanças são testadas de verdade primeiro. |

Cada mudança nasce numa branch própria, criada a partir da `development`
(ex.: `feature/area-de-transferencia`). Ela é mesclada na `development`, depois na `homolog` e, com
tudo testado, na `main`.

```text
feature/...  ──►  development  ──►  homolog  ──►  main
```

## Para o desenvolvedor

Requisitos: Python 3.12 e Node 20 ou mais novo.

```powershell
pip install -r requirements.txt
scripts\build_exe.ps1       # gera dist\SessionDesk.exe
scripts\build_server.ps1    # gera dist\SessionDesk-Servidor.exe
```

- **Opcional:** coloque o endereço do servidor e a impressão digital em
  `src/sessiondesk/server_config.py` antes de gerar. Assim ninguém precisa digitar o servidor.
- **Levar os .exe para o notebook:** no GitHub, abra **Releases > Draft a new release** e anexe os
  dois arquivos da pasta `dist`. A pasta `dist` não vai para o repositório.
- **Atualizações:** quem já tem o programa vê um aviso com o botão **"Atualizar"** quando você
  publica uma versão nova. Ele confere ao abrir e a cada 10 minutos, inclusive na tela de login. Se ninguém clicar em 12 h, ele se
  atualiza sozinho quando não houver visitantes. Para configurar, uma vez só:
  1. Crie no GitHub um repositório **público** vazio, ex.: `sessiondesk-releases`. Ele guarda só os
     `.exe`; o código continua no repositório privado.
  2. Em `src/sessiondesk/server_config.py`, coloque `UPDATE_REPO = "seu-usuario/sessiondesk-releases"`.
  3. Crie um token em <https://github.com/settings/personal-access-tokens/new>: só esse
     repositório, permissão **Contents: Read and write**. Salve em `secrets\github_token.txt`.

  Para publicar cada versão nova: aumente `__version__` em `src/sessiondesk/__init__.py` e rode
  `scripts\publicar.ps1`. Ele gera, assina e envia o `.exe`.
- **`secrets/`** guarda a chave que assina as atualizações. Ela nunca vai para o GitHub (está no
  `.gitignore`). Faça backup dela.
- O servidor também roda em Linux: veja `relay/LEIA-ME.md`.

### Estrutura

```text
run.py                    ponto de entrada do programa
src/sessiondesk/          programa: captura de tela, criptografia, conexão, API local, atualização
web/                      interface (React + Vite)
relay/                    servidor de contas e ponto de encontro (+ versão para Windows)
scripts/                  gerar os .exe, assinar e publicar versões
assets/                   ícone
```
