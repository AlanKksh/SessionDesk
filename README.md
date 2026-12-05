# SessionDesk

Acesso remoto parecido com o AnyDesk. Cada usuário do Windows tem o próprio ID, porta e senha, e
várias pessoas podem controlar usuários diferentes do mesmo PC ao mesmo tempo. Sem limite de tempo
e sem custo mensal.

- `SessionDesk.exe`: o programa. Cada pessoa instala no próprio usuário do Windows.
- `SessionDesk-Servidor.exe`: o servidor (contas + ponto de encontro). Fica **só no notebook**.
- A rede entre os PCs é o **Tailscale**: grátis para uso pessoal, sem cartão, funciona atrás de
  CGNAT. O servidor só aceita conexões vindas dessa rede.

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

## Cada pessoa que vai usar (amigos, outros PCs)

1. Você cria o usuário na aba **Usuários** do SessionDesk (a senha padrão sugerida é `nome123456`).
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
  publica uma versão nova. Ele confere ao abrir e a cada hora. Se ninguém clicar em 12 h, ele se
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
