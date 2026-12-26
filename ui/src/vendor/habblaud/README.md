# Habblaud — arte do escritório Geppetto

Origem: https://github.com/marmottajr/habblaud
Commit: `faa1a012b5fbf632c66dc6801c5383e53a542406`.
Licença MIT, copyright © 2026 Márcio Junior: veja [LICENSE](LICENSE), preservada integralmente.

Copiados o módulo de arte procedural `client/src/art/` e suas dependências alcançáveis
(PixelBuf, sprites, personagens/aparência/cabelo/poses, móveis, pisos, paredes, temas,
ícones), `shared/appearance.ts`/`shared/world/appearance-flat.ts`, `shared/hash.ts` e o cálculo puro de
luz `world/render/daylight.ts`. Nenhum bitmap externo é necessário.

Adaptações: propriedades dos construtores de PixelBuf/Cache explícitas para
`erasableSyntaxOnly`; `shared/i18n.ts` reduzido aos rótulos originais em português;
`DaylightMode` declarado localmente para não carregar o contrato do mundo original.
O restante da arte mantém a implementação original. O bundler elimina exports não usados.

Integração própria em `ui/src/components/office/`: adaptador puro store → salas (só sessões em andamento),
simulação determinística de chegada/entrega/saída, composição genérica do prédio em Canvas e temas de
cenário (`themes/`: Escritório, Cyberpunk, Academia; contrato em `themes/types.ts`).
`Stage.tsx` fornece nomes/tooltips, diretório acessível, cotas e navegação entre sessões.
As animações refletem estados agregados do Geppetto, não ferramentas/comandos individuais.
Idle continua sendo um CLI aberto: entrega o resultado e toma café; o personagem só
sai definitivamente em exited/killed/failed/hidden ou ao encerrar o workspace; a sala de uma sessão
encerrada some (sem jardim).

Ficaram de fora: servidor, leitura de arquivos Claude, rede/World online, módulos mod,
Docker, áudio, assets de imagem, editor de personagens, jogos/economia social, sazonalidade,
UI/terminal e store/WebSocket originais. Conversas/café são poses locais decorativas.
Não há conexão com serviços Habblaud nem novas dependências de runtime.

Verificação da integração: `node --test ui/tests/office.test.mjs` a partir da raiz;
`npm run lint` e `npm run build` em `ui/`.
