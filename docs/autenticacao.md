# Autenticação e controle de acesso

O Streamlit autentica o visitante com Google via OpenID Connect. `app.py` usa `st.login()` com o provedor padrão da seção `[auth]`, lê a identidade em `st.user` e encerra a sessão do ERP com `st.logout()`. No Community Cloud, o callback correspondente é `https://rauvotech-erp.streamlit.app/oauth2callback`. A configuração OIDC deve fornecer as declarações `iss`, `email`, `email_verified` e `sub`. [Documentação do Streamlit](https://docs.streamlit.io/develop/concepts/connections/authentication) · [Documentação do Google](https://developers.google.com/identity/openid-connect/openid-connect)

## Configuração local

Registre `http://localhost:8501/oauth2callback` como URI de redirecionamento autorizada do cliente OAuth do tipo Aplicativo da Web. Use o mesmo valor em `redirect_uri` da seção `[auth]`. O [guia rápido do README](../README.md#guia-rápido-no-windows) contém o exemplo fictício de `.streamlit/secrets.toml`, as etapas de configuração do banco e o comando de execução. Mantenha os valores reais no ambiente de execução, fora do controle de versão.

## Fluxo de acesso

1. `app.py` limpa `st.session_state["usuario_atual"]` no início de cada execução. A tela de login é exibida para visitantes sem sessão autenticada.
2. `services/autorizacao.py` exige emissor Google, `email_verified` igual ao booleano `True`, e-mail e `sub`. O e-mail passa por remoção de espaços nas extremidades e conversão para minúsculas.
3. `database/usuarios.py` consulta `rauvotech.usuarios` por e-mail com parâmetro do psycopg na transação existente. O serviço exige cadastro ativo e um dos perfis previstos no esquema. Se `google_sub` estiver preenchido, exige igualdade com o `sub` autenticado. Se estiver nulo, o vínculo é pelo e-mail verificado previamente cadastrado. O login apenas consulta o cadastro.
4. Após a autorização, o ERP exibe nome e perfil do cadastro e registra o objeto `UsuarioAutorizado` em `st.session_state["usuario_atual"]`. As operações auditadas usam o identificador interno do usuário para registrar o responsável. Os três perfis podem navegar nos módulos. As permissões de gravação e exclusão dependem do perfil e da operação.
5. A consulta ocorre a cada execução do app, antes de registrar ou executar qualquer módulo. Mudanças de perfil ou desativações são refletidas na próxima execução. Falhas de consulta bloqueiam o acesso e exibem uma mensagem genérica.

A política SQL de instalação nova concede a `rauvotech_app` leitura em `usuarios` e `UPDATE` somente em `atualizado_em`. Essa coluna atende ao requisito de bloqueio `FOR SHARE` da validação de técnicos da OS. E-mail, vínculo Google, perfil e situação ativa ficam protegidos. A manutenção desses cadastros cabe ao papel administrativo. Instalações existentes precisam de revisão e aplicação manual da proposta, seguida da verificação de privilégios diretos, por coluna, de `PUBLIC` e de papéis associados. [Proposta SQL](../database/usuarios_permissoes_migracao_proposta.sql) · [Diagnóstico](../database/usuarios_verificar_permissoes.sql)

O botão **Sair do sistema** remove a identidade interna da sessão e aciona o logout do Streamlit. A conta Google permanece conectada ao navegador, e abas do ERP que já tinham sessões abertas seguem o comportamento de sessões independentes do Streamlit. [Comportamento de logout e cookies do Streamlit](https://docs.streamlit.io/develop/concepts/connections/authentication#user-cookies-and-logging-out)

## Cadastro inicial

Use o nome e o e-mail reais da conta Google autorizada. O e-mail fica em minúsculas e sem espaços nas extremidades. O perfil do primeiro usuário é `administrador` e `ativo` assume `TRUE` pelo padrão da tabela. Preencha `google_sub` quando o identificador da conta estiver disponível por fonte confiável. O ID e as datas são gerados pelo banco.

## Testes locais

```powershell
$env:RAUVOTECH_MODO_TESTE = '1'
$env:RAUVOTECH_POOL = '0'
.\.venv\Scripts\python.exe -m tests.executar_unitarios
```

Execute na raiz do repositório. O executor bloqueia a conexão padrão antes da descoberta dos testes. A suíte usa identidades e conexões simuladas. A validação ponta a ponta do login requer um ambiente executável com callback configurado e cadastro autorizado. Veja também as [instruções de testes locais](../README.md#testes-e-diagnóstico-de-desempenho).
