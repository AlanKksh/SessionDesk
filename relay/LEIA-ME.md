# Servidor do SessionDesk (passagem + contas) — custo zero

Um único arquivo (`relay_server.py`). Ele faz três coisas:

1. **Contas**: só quem tem um usuário criado por você (a conta mestre) consegue usar o programa,
   tanto para ser acessado quanto para acessar. Quem souber o ID mas não tiver conta é recusado.
2. **Passagem**: repassa a conexão entre os PCs. A imagem e o teclado/mouse vão criptografados de
   ponta a ponta. O servidor não consegue ver a tela nem a senha de acesso do PC.
3. **Atualizações**: entrega as versões novas, assinadas digitalmente, para o botão "Atualizar".

Toda a comunicação com o servidor usa TLS. O programa memoriza a "impressão digital" do certificado
e recusa qualquer outro servidor que tente se passar pelo seu.

## 1. Criar a VM grátis (Oracle Cloud "Always Free")

1. Crie a conta em <https://www.oracle.com/cloud/free/>. O cartão serve só para verificação; os
   recursos marcados como **Always Free** não são cobrados.
2. **Compute > Instances > Create instance**
   - Imagem: **Ubuntu 22.04 ou 24.04**
   - Shape: **VM.Standard.A1.Flex** (1 OCPU, 6 GB) ou **VM.Standard.E2.1.Micro**, ambos "Always Free eligible".
   - Baixe a chave SSH oferecida.
3. Libere a porta: **Networking > Virtual Cloud Networks > (sua VCN) > Security Lists > Default >
   Add Ingress Rule**: Source `0.0.0.0/0`, protocolo **TCP**, porta **21116**.

## 2. Instalar o servidor

Entre por SSH (`ssh -i chave.key ubuntu@IP_PUBLICO`) e rode:

```bash
sudo iptables -I INPUT -p tcp --dport 21116 -j ACCEPT
sudo apt-get install -y iptables-persistent python3-cryptography openssl && sudo netfilter-persistent save
sudo mkdir -p /opt/sessiondesk && sudo chown ubuntu /opt/sessiondesk && chmod 700 /opt/sessiondesk
# do seu PC: scp -i chave.key relay/relay_server.py relay/sessiondesk-relay.service ubuntu@IP_PUBLICO:/opt/sessiondesk/
```

## 3. Criar a conta mestre (a sua)

```bash
cd /opt/sessiondesk
python3 relay_server.py --add-admin admin      # pergunta seu nome e uma senha forte
python3 relay_server.py --fingerprint         # mostra a impressão digital: anote
```

Na primeira execução ele gera o certificado TLS e os arquivos `users.json`, `tokens.json`, `ids.json`,
`cert.pem` e `key.pem`. Eles ficam nessa pasta, que é privada: **não compartilhe**. As senhas ficam
guardadas como hash scrypt, ninguém consegue lê-las, nem você.

## 4. Deixar ligado 24 h

```bash
sudo cp /opt/sessiondesk/sessiondesk-relay.service /etc/systemd/system/
sudo systemctl enable --now sessiondesk-relay
sudo systemctl status sessiondesk-relay     # deve aparecer "active (running)"
```

Ele volta sozinho se a VM reiniciar ou se o processo cair.

## 5. Gravar o servidor no programa (recomendado)

No seu PC, edite `src/sessiondesk/server_config.py` antes de gerar o .exe:

```python
DEFAULT_RELAY = "IP_PUBLICO:21116"
DEFAULT_FINGERPRINT = "a impressão digital do passo 3"
```

Depois rode `scripts\build_exe.ps1`. O `dist\SessionDesk.exe` gerado já vem apontando para o seu
servidor e só confia nele. Quem instala só precisa digitar usuário e senha.

Se você não preencher esses campos, cada pessoa digita o endereço na tela de login. O programa então
memoriza o primeiro servidor que responder.

## 6. Dia a dia (pela aba "Usuários" do programa, entrando com a conta mestre)

- **Criar usuário**: informe o usuário (ex.: `maria`). A senha padrão de todos é `Inicial123456`; no primeiro login a pessoa cria a dela. A conta mestre é protegida: ninguém consegue redefinir, desativar, excluir ou rebaixar.
  Passe usuário e senha padrão para a pessoa.
- **No primeiro login**, a pessoa é obrigada a criar a senha dela. Até fazer isso, ela não fica
  acessível nem consegue acessar ninguém.
- **Esqueceu a senha?** Clique em **Redefinir senha**. Volta para a senha padrão, a pessoa é
  desconectada e cria uma senha nova no próximo login.
- **Desativar** desconecta a pessoa na hora e bloqueia o login. **Excluir** apaga a conta.
- **Tornar admin** dá a outra pessoa o poder de administrar usuários.

Esqueceu a senha da conta mestre? Na VM: `python3 relay_server.py --add-admin admin` (define uma nova) e depois `sudo systemctl restart sessiondesk-relay`.

## 7. Publicar uma atualização

```powershell
# no seu PC, depois de aumentar __version__ em src/sessiondesk/__init__.py:
scripts\build_exe.ps1
python scripts\release.py          # assina com secrets\release_private.key -> dist\update\
scp -i chave.key dist\update\* ubuntu@IP_PUBLICO:/opt/sessiondesk/updates/
```

Os programas instalados mostram o botão "Atualizar". Sem visitantes conectados, também se atualizam
sozinhos. Uma versão sem a sua assinatura é recusada. Guarde `secrets\release_private.key` com cuidado
e faça backup.

## Testar num PC seu antes

```bash
python relay_server.py --add-admin admin
python relay_server.py --port 21116
```
