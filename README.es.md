<div align="center">
  <img src="site/assets/promptpartner-mark-amber.svg" width="72" height="72" alt="PromptPartner mark">
  <p>
    <a href="https://github.com/PromptPartner/agentsmith/actions/workflows/verify.yml"><img alt="Verification" src="https://github.com/PromptPartner/agentsmith/actions/workflows/verify.yml/badge.svg?branch=master"></a>
    <a href="https://github.com/PromptPartner/agentsmith/releases/latest"><img alt="Latest release" src="https://img.shields.io/github/v/release/PromptPartner/agentsmith"></a>
    <a href="LICENSE"><img alt="MIT license" src="https://img.shields.io/badge/license-MIT-14213D.svg"></a>
  </p>
  <p>
    <a href="README.md">English</a> · <a href="README.de.md">Deutsch</a> · <strong>Español</strong> · <a href="README.fr.md">Français</a> · <a href="README.zh-CN.md">简体中文</a>
  </p>
</div>

# AgentSmith — el arnés de agentes de código abierto para Claude Code, Codex y más

**La IA hace el trabajo. Con AgentSmith trabaja como un buen empleado.**

**Pruebas antes de dar por terminado el trabajo.**

**Tu IA dice «terminado». ¿Cómo lo sabes?**

Claude Code y Codex tienen un nombre equivocado: hacen mucho más que código. Trabajan con hojas de cálculo, escriben ofertas, investigan, preparan campañas y crean software. Son rápidos y parecen seguros. Pero las filas que faltan, la fuente equivocada y la página rota las tienes que encontrar tú, muchas veces después de enviar el archivo.

Con AgentSmith, la IA muestra cómo ha trabajado. Le da tus reglas al agente, define qué significa «terminado» en cada tipo de trabajo y guarda las pruebas. Le encargas trabajos más grandes y ves qué se comprobó antes de poner tu nombre.

## Por qué no basta con un gran modelo

El mejor empleado nuevo del mundo tampoco conoce tu empresa el primer día. Un modelo más inteligente no cambia eso. No conoce tus reglas de precios, ni sabe qué error te cuesta un cliente o qué estás dispuesto a firmar.

|  | El agente de IA solo | Con AgentSmith |
|---|---|---|
| Tus reglas | Sabe lo que te acuerdas de decirle | Escritas una vez, cargadas en cada sesión |
| «Terminado» | Lo decide el agente | Lo decides tú, para cada tipo de trabajo |
| Pruebas | Solo tienes su palabra | Ves qué se comprobó y qué no |
| Un error | Puede volver la semana que viene | Se convierte en una regla o comprobación nueva que apruebas tú |
| Acciones de riesgo | Depende de los ajustes de la herramienta | Tiene que parar y preguntar. Una protección opcional bloquea comandos destructivos de Git y la lectura de archivos secretos |

Para una tarea pequeña y clara quizá no lo necesites, y [nuestra propia prueba](compatibility/evaluations/head-to-head/2026-12-02-results.md) lo dice. AgentSmith es para trabajos en los que un error te cuesta algo.

## Cómo funciona

1. **Dices qué necesitas,** con palabras normales.
2. **La IA recibe tus reglas** y sabe qué significa «terminado» en este tipo de trabajo.
3. **Hace el trabajo y lo comprueba.** ¿Faltan filas? ¿Existe la fuente? ¿Funciona de verdad el software?
4. **Recibes el resultado con las pruebas:** qué se comprobó y qué no.

Con el software puede ir más lejos: un agente lo crea, otro lo comprueba y al final decide una persona.

![AgentSmith en cuatro pasos: dices qué necesitas, la IA recibe tus reglas, trabaja y comprueba, recibes el resultado con pruebas. Los errores se convierten en reglas o comprobaciones nuevas que aprueba una persona.](docs/assets/agentsmith-explainer.es.svg)

## Tres ciclos: pensar, trabajar, aprender

Un buen empleado no empieza a escribir de inmediato ni se queda con el primer borrador. AgentSmith da a la IA esa misma costumbre:

1. **Pensar.** La IA investiga con fuentes reales y escribe un plan. Un segundo revisor lo mira y tú lo apruebas.
2. **Trabajar.** Hace el trabajo, lo comprueba, lo corrige y lo comprueba otra vez. Tras demasiados intentos fallidos tiene que parar y preguntarte.
3. **Aprender.** Un error se convierte en una regla o comprobación nueva. Tú la apruebas, y la siguiente tarea empieza mejor.

![Tres ciclos. Pensar: pregunta, investigación, plan, segunda revisión, tú apruebas. Trabajar: hacer, comprobar, corregir, comprobar otra vez. Aprender: un error se convierte en una regla o comprobación nueva.](docs/assets/agentsmith-loops.es.svg)

Una tarea pequeña puede ir directamente a «Trabajar». Las skills de investigación y planificación son opcionales: se añaden con `--with-skills`. Más información: [Loops and earned autonomy](docs/39-loops-and-autonomy.md) (en inglés).

## La autonomía se gana, no se activa

No le darías todas las llaves a un empleado nuevo el primer día. Con una IA pasa lo mismo. Primero la observas, después solo informa, luego hace acciones pequeñas y seguras, y solo entonces trabaja sola dentro de límites claros. Si hay una sorpresa, vuelve al primer paso el mismo día.

![Cuatro pasos hacia más autonomía: tú observas, solo informa, acciones pequeñas y seguras, trabaja sola. Tras una sorpresa vuelve al primer paso.](docs/assets/agentsmith-autonomy.es.svg)

Es una guía, y tú decides cada paso. Las ejecuciones sin supervisión existen hoy para software, con presupuesto, un interruptor de parada y un revisor separado. Una persona integra el resultado.

## Qué puedes encargar

| Trabajo | Por ejemplo | Antes de estar «terminado» |
|---|---|---|
| Datos y hojas de cálculo | Limpiar una lista, crear un informe mensual | Ninguna fila perdida, totales correctos, un registro seguido de principio a fin |
| Documentos y ofertas | Propuestas, informes, manuales | Los datos coinciden con las fuentes, los enlaces funcionan, se abrió el archivo final |
| Investigación | Mercados, competidores, diligencia debida | Cada afirmación importante tiene una fuente que la respalda |
| Marketing | Campañas, boletines, páginas web | Datos y audiencia revisados, una persona aprueba el envío |
| Trabajo de oficina | Clasificar, planificar, resumir | Nada olvidado, lugar correcto, aprobación si hace falta |
| Diseño | Presentaciones, diagramas, imágenes | Revisado como archivo final, encaja con la marca |
| Software e informática | Funciones, correcciones, servidores | Las pruebas pasan y se ejecutó de verdad |
| Revisiones de seguridad | Sistemas y derechos de acceso | Hallazgos reproducidos, correcciones probadas de nuevo |

Algunas de estas comprobaciones son comandos que se ejecutan solos. Otras son pasos de revisión para el agente y para ti. Los detalles están en los [perfiles de trabajo](#perfiles-de-trabajo).

## Aprende de los errores, y tú mantienes el control

Cuando algo sale mal, `agentsmith new-feedback` abre un registro con cinco pasos: qué pasó, por qué fue posible, la corrección más pequeña, dónde queda y cómo sabes que funciona. La mejor corrección es una comprobación, porque el agente no puede olvidarla. No es una IA que se reescribe a sí misma: una persona aprueba cada cambio.

PromptPartner usa su propia versión de este arnés desde hace más de 12 meses y la mejora cada mes. El repositorio público empezó en julio de 2026.

## Con qué agentes funciona

| Agente | Qué obtienes hoy |
|---|---|
| Claude Code, Codex | Todas las funciones. Los registros de prueba con los programas reales son [públicos](compatibility/evaluations) |
| 16 más, como Cursor, GitHub Copilot y Gemini CLI | Las reglas en el lugar donde las lee cada herramienta. Aún sin probar con los programas reales |
| OpenClaw, Hermes | Experimental: reglas, skills y una protección que bloquea acciones peligrosas, en un espacio de trabajo. [Qué funciona hoy](docs/37-personal-assistants.md) |

## Preguntas frecuentes

### ¿No bastan Claude Code y Codex por sí solos?

Para una tarea pequeña y clara, muchas veces bastan. Probamos cinco tareas pequeñas de programación y los dos modelos lo hicieron más o menos igual de bien sin AgentSmith. Lo hemos [publicado](compatibility/evaluations/head-to-head/2026-12-02-results.md). Pero un modelo potente sigue sin conocer tus reglas, y cuando dice «terminado» solo tienes su palabra. AgentSmith añade las reglas, las comprobaciones y las pruebas.

### ¿El próximo modelo no hará que esto sobre?

Hará que sobren algunas reglas, y esas las quitamos. Para Opus 5.5 y GPT-6.2 redujimos las reglas por defecto a unas 100 líneas, [después de una prueba](compatibility/evaluations/head-to-head/2026-12-03-tiers-results.md). Queda lo que ningún modelo puede saber: cómo trabajas, qué significa «terminado» para ti y qué necesita tu aprobación.

### ¿Claude Code no es ya un arnés de agentes?

Sí. Claude Code y Codex son arneses: dan a un modelo herramientas, archivos y un lugar de trabajo. AgentSmith es la capa de encima. Añade tus reglas, tus comprobaciones y las pruebas, y las conserva cuando cambias de herramienta o de modelo.

### ¿Por qué una IA dice «terminado» cuando no lo está?

Un modelo de lenguaje escribe texto que encaja. «Todas las pruebas pasan» es fácil de escribir, aunque no se haya ejecutado ninguna. Por eso AgentSmith no solo pregunta al agente. `agentsmith verify` ejecuta tus comprobaciones como comandos reales y guarda el resultado.

### ¿No puedo escribir simplemente un CLAUDE.md o AGENTS.md?

Sí, y es un buen comienzo. AgentSmith escribe esos archivos por ti y añade lo que un archivo de texto no puede hacer: comprobaciones que se ejecutan, un recibo de cada resultado y un método fijo para convertir un error en una comprobación nueva.

### No programo. ¿Es para mí?

Sí. Hay perfiles de trabajo para datos, documentos, investigación, marketing, operaciones y diseño. Para instalarlo abres una terminal una vez, o se lo pides a tu agente de IA. El software tiene hoy más comprobaciones automáticas. En otros trabajos, más comprobaciones son pasos de revisión para el agente y para ti.

### ¿Da mejores resultados? ¿Cuesta más?

No hemos demostrado que dé mejores resultados, y lo decimos. En nuestra prueba de programación, Claude superó 29 de 30 tareas con las reglas completas y 27 de 30 sin ellas, una diferencia demasiado pequeña para decidir. Codex las superó todas en ambos casos. Las reglas completas también gastaron más: un 54 % más de coste con Claude y un 75 % más de tokens con Codex. Las reglas ligeras, hoy las de por defecto, usaron [un 19 % y un 7 % menos que las completas](compatibility/evaluations/head-to-head/2026-12-03-tiers-results.md).

### ¿Dónde está la trampa?

La instalación lleva algo de tiempo, y las reglas y comprobaciones gastan algunos tokens más. AgentSmith en sí es gratis, tiene licencia MIT y funciona en tu ordenador, sin cuenta. Pagas tu herramienta de IA como antes, y ella trata tus datos como antes. La instalación muestra el plan antes de escribir nada, y puedes [desinstalarlo](INSTALL.md). PromptPartner lo creó para su propio trabajo y sigue usando su propia versión.

## Qué incluye la versión actual

> **Estado: diciembre de 2026.** Ajustado para **Claude Opus 5.6** en Claude Code y **GPT-6.3** en Codex.
> Las reglas predeterminadas **lean** contienen solo lo que un modelo de vanguardia no puede saber o no
> debe decidir por sí solo; las comprobaciones de tu proyecto se encargan del resto.
> [Qué cambió y por qué](docs/33-rule-tiers.md).
>
> **Por qué:** los modelos de vanguardia actuales ya trabajan como pedían la mayoría de las reglas de
> proceso. En una prueba fijada de antemano, con Claude Opus 5.5 y GPT-6.2 y cinco tareas pequeñas de programación, las reglas
> ligeras no quedaron por detrás de las completas (Claude 29/30 frente a 30/30, Codex 30/30 frente
> a 30/30) y costaron un 19 % y un 7 % menos. Los modelos más antiguos o pequeños conservan las reglas completas con `--tier guided`. [Resultados](compatibility/evaluations/head-to-head/2026-12-03-tiers-results.md).

Tu agente puede hacer el trabajo. AgentSmith hace que demuestre el resultado. Ejecuta las
comprobaciones de tu proyecto, registra un comprobante de cada resultado y, en las ejecuciones
desatendidas, mantiene un verificador independiente entre «el agente dice que terminó» y «terminado».
También mide, con y sin tus reglas, qué cambian realmente esas reglas.

- **Reglas ligeras para modelos de vanguardia.** Unas 100 líneas: quién eres, cuándo detenerse y preguntar, secretos, comandos de Git destructivos, identidad y qué significa «terminado» para tu tipo de trabajo. Las reglas de proceso que los modelos actuales ya siguen se han eliminado.
- **Comprobaciones, no recordatorios.** `agentsmith verify` ejecuta las comprobaciones de `.harness/verify.conf` y escribe un comprobante; un hook pre-commit opcional bloquea los commits con aspecto de secreto.
- **Medido, no supuesto.** La evaluación cara a cara ejecuta las mismas tareas con reglas ligeras, guiadas o sin reglas, y las juzga con una regla fijada de antemano. Por ahora, las tareas son de programación. Publicamos nuestros resultados, incluido «no demostrado».
- **Una fábrica de software supervisada.** Lleva una especificación aprobada hasta un cambio comprobado: un agente lo desarrolla, se ejecutan tus comprobaciones y un verificador independiente revisa las pruebas. Las ejecuciones tienen sandbox, presupuestos y un límite de intentos, no tienen red, y una persona fusiona. Esta parte funciona con Claude Code y Codex y requiere instalar desde el código fuente; la aplicación independiente todavía no puede ejecutarla.
- **Comprobaciones para datos y archivos de oficina.** `agentsmith check` encuentra filas que faltan, totales incorrectos y claves rotas en archivos de datos, errores en libros de Excel y restos como comentarios o texto provisional en archivos de Word y PowerPoint. Es experimental.
- **OpenClaw y Hermes, experimental.** AgentSmith instala sus reglas, skills y la protección de llamadas a herramientas en un espacio de trabajo del asistente. Todavía no ejecuta allí trabajo verificado. [Qué funciona hoy](docs/37-personal-assistants.md).
- **Nivel guiado para otros modelos.** `--tier guided` añade las reglas de proceso completas para modelos más pequeños o locales que demuestren necesitarlas.

**Prueba la diferencia con una tarea.** [Ejecuta la demo desechable](docs/02-your-first-hour.md):
reproduce un fallo, haz una corrección acotada e inspecciona las pruebas. O
[consulta el conjunto de pruebas existente](docs/demos/first-verified-loop/README.md), que incluye
el test fallido, la verificación, el resultado del flujo real, el comprobante y el traspaso y la reanudación.

Cuando tus comprobaciones sean fiables, explora las [ejecuciones finitas de creador y verificador](docs/21-autonomous-runs.md)
con un alcance aprobado y límites explícitos.

## Configurar AgentSmith

Elige una de las dos vías. Ambas usan la misma configuración guiada y generan los mismos archivos de proyecto.

### 1. Configuración manual

1. Descarga la aplicación independiente para macOS, Windows o Linux desde la [versión más reciente](https://github.com/PromptPartner/agentsmith/releases/latest). Las compilaciones para macOS y Windows actualmente no están firmadas, por lo que tu sistema operativo puede pedirte confirmación antes de ejecutarlas.
2. Abre un terminal y ejecuta `agentsmith`.
3. Responde a las preguntas guiadas. AgentSmith muestra el plan exacto antes de escribir nada.

El asistente puede configurar un proyecto existente o crear una carpeta vacía e inicializar Git para uno nuevo. La aplicación independiente incluye su entorno de ejecución; no requiere Python.

### 2. Pídeselo a tu agente

Pega este texto en Claude Code, Codex u otro agente compatible:

```text
Install AgentSmith for this project. Follow the official agent guide at
https://github.com/PromptPartner/agentsmith/blob/master/AGENT-INSTALL.md
Inspect the project first, explain your profile recommendation in plain language,
show me the exact installation plan, and ask once before applying it.
```

El agente inspecciona el repositorio sin ejecutar código del proyecto, recomienda un perfil basándose en las pruebas encontradas, muestra una vista previa de los archivos gestionados, instala AgentSmith y ejecuta la comprobación de diagnóstico.

> Compilar AgentSmith desde el código fuente está pensado para colaboradores y automatización avanzada. Consulta la [referencia de instalación](INSTALL.md).

## ¿Proyecto nuevo o existente?

| Punto de partida | Qué hace AgentSmith | Qué no hace |
|---|---|---|
| Proyecto existente | Inspecciona los archivos, recomienda un perfil, conserva el contenido ajeno y añade reglas gestionadas y una estructura de verificación. | No ejecuta el proyecto durante la inspección ni sustituye la configuración existente del proyecto. |
| Proyecto nuevo | Crea o valida una carpeta vacía, inicializa Git y añade AgentSmith. | No elige ni genera un framework de aplicación. Tu agente puede crear la aplicación después de la configuración. |

La configuración por proyecto es la opción predeterminada porque las reglas viajan con el repositorio y los colaboradores pueden revisarlas. En **Opciones avanzadas** hay disponible un núcleo de ámbito de usuario para todos los proyectos. Una configuración por capas combina ese núcleo del usuario con un pequeño perfil específico del proyecto. Consulta las [configuraciones por proyecto, de ámbito de usuario y por capas](INSTALL.md#where-the-rules-live).

## Perfiles de trabajo

Un perfil indica al agente qué significa «terminado» para el trabajo en cuestión. El asistente recomienda un perfil y muestra las pruebas encontradas en los archivos que respaldan su elección. Puedes aceptarlo o ver la lista completa.

| Perfil | Úsalo para | Prueba principal |
|---|---|---|
| `software-dev` | Funcionalidades, correcciones, refactorizaciones, aplicaciones, bibliotecas e interfaces de producto | Compilación, comprobaciones, pruebas, revisión de seguridad, ejecución real |
| `devops-setup` | Instaladores, CI, contenedores, configuración y despliegues | Simulación, idempotencia, reversión, flujo real de despliegue |
| `marketing-outreach` | Campañas, correo electrónico, boletines, textos para páginas de destino y trabajo de CRM | Revisión de audiencia y datos, enlaces, visualización, aprobación del envío |
| `document-creation` | Informes, propuestas, especificaciones, manuales y wikis | Exactitud de las fuentes, estructura, enlaces, revisión del archivo renderizado |
| `data-crunching` | Limpieza de datos, análisis, SQL, métricas y ETL | Reproducibilidad, totales, casos límite, inspección del resultado |
| `general-admin` | Clasificación, planificación, organización, resúmenes y operaciones rutinarias | Exhaustividad, resultado fiel, comprobaciones de destino y aprobación |
| `deep-research` | Diligencia debida, estudios de mercado e investigaciones con citas | Calidad de las fuentes, cobertura de afirmaciones, citas, revisión de la síntesis |
| `creative-design` | Diagramas, presentaciones, recursos de marca, imágenes y vídeo | Brief, revisión visual y de exportación, accesibilidad, coherencia de marca |
| `security-audit` | Modelos de amenazas, revisiones de seguridad, pruebas de penetración y auditorías de IAM | Reproducción, pruebas de gravedad, corrección, repetición de pruebas |

`autonomous-loops` es un modificador avanzado para trabajos programados o desatendidos. Combínalo con el perfil de trabajo principal; no lo uses por sí solo. La [guía de perfiles](docs/07-how-to-pick-a-profile.md) explica los casos dudosos, cómo cambiar de perfil y cómo combinarlos.

## Qué se instala

- `AGENTS.md` es el acuerdo canónico del proyecto, en el nivel ligero salvo que elijas `--tier guided`. Claude Code también recibe un archivo `CLAUDE.md` generado que lo importa, así que hay un solo conjunto de reglas.
- `.harness/verify.conf` define las comprobaciones reales de este proyecto.
- `.agentsmith/state.json` registra solo los ajustes propiedad de AgentSmith para que las actualizaciones y la eliminación conserven el contenido ajeno.
- Las skills, los servidores MCP y los hooks opcionales están disponibles en el paso avanzado, que permanece contraído de forma predeterminada.

El modo de permisos cauteloso es el predeterminado. AgentSmith nunca interpreta que un servicio externo conectado da permiso para escribir en él.

## Ver las pruebas

El [primer ciclo verificado](docs/demos/first-verified-loop/README.md) registra una prueba que falla antes de la corrección, una verificación correcta después, la ejecución de un comando real, un recibo y un traspaso que permite reanudar el trabajo. El [registro de compatibilidad](config/agents.json) distingue entre la compatibilidad con instrucciones y el comportamiento nativo probado.

## Documentación y comunidad

- [Referencia de instalación](INSTALL.md)
- [Mapa de la documentación](docs/README.md)
- [Cómo la verificación se convierte en pruebas](docs/03-verify-means-evidence.md)
- [Compatibilidad con agentes](docs/22-compatibility-contract.md)
- [Cómo contribuir](CONTRIBUTING.md) y [soporte](SUPPORT.md)
- [Política de seguridad](SECURITY.md) y [código de conducta](CODE_OF_CONDUCT.md)

Con licencia MIT. Creado por [PromptPartner](https://promptpartner.ai/).
