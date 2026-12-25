# Security | Nueve etapas encadenadas

El cierre local de sensores en 087b8671e356650924a895e11892dad20c4a80ef es el punto de partida. Cada etapa usa un chat nuevo y una rama nueva desde el commit final verificado de la anterior. No se fusionan ramas ni se publica. Los números de los apartados internos se conservan para rastrear el mandato original. La numeración 01 a 09 indica el orden de ejecución.

| Etapa | Prompt | Rama |
| --- | --- | --- |
| 01 | [Pedidos móviles y atribución de ventas](01-commercial-mobile-orders.md) | codex/commercial-mobile-orders |
| 02 | [Campañas, rankings y premios de clientes](02-commercial-customer-incentives.md) | codex/commercial-customer-incentives |
| 03 | [Equipo, jornadas, incentivos y comisiones](03-commercial-team-incentives.md) | codex/commercial-team-incentives |
| 04 | [Infraestructura de IA local y recursos](04-local-ai-infrastructure.md) | codex/local-ai-infrastructure |
| 05 | [Asistente de seguridad de Frigate](05-security-ai-assistant.md) | codex/security-ai-assistant |
| 06 | [Asistente comercial y consultas verificables](06-commercial-ai-assistant.md) | codex/commercial-ai-assistant |
| 07 | [Aprendizaje adaptativo y modelos supervisados](07-adaptive-learning.md) | codex/adaptive-learning |
| 08 | [Integración y revisión de arquitectura](08-platform-integration.md) | codex/platform-integration |
| 09 | [Validación final, instalación y recuperación](09-release-validation.md) | codex/release-validation |

## Control de alcance

La automatización verifica chat finalizado, rama correcta, commit descendiente del padre, pruebas, traspaso y árbol limpio. Si hay un bloqueo, no abre otra etapa. Una aprobación local no habilita operaciones reales ni implica que equipos de terceros hayan sido validados.

Los dos mapas existentes son el horario de entradas de Insights y el de movimiento de Frigate. La permanencia dentro del local no mide espera en caja. No se asignó una función nueva de análisis de filas en esta secuencia.

## Trazabilidad del mandato

Las instrucciones de inicio único y rama única se reemplazaron por nueve traspasos. Todas las secciones técnicas se conservan. Los casos comunes se ejecutan según el alcance y vuelven a verificarse en conjunto. [Mandato original de referencia](mandato-original.txt).

| Apartado | Etapas que reciben el texto |
| --- | --- |
| 1. Antes de editar | 01, 02, 03, 04, 05, 06, 07, 08, 09 |
| 2. Arquitectura para mantener orden | 01, 02, 03, 04, 05, 06, 07, 08, 09 |
| 3. Inferencia local y convivencia con el grabador | 04, 07, 09 |
| 4. Asistente de seguridad | 05 |
| 5. Asistente comercial | 06 |
| 5 bis. Pedidos móviles, atribución, rankings y recompensas | 01, 02, 03 |
| A. Orden del proyecto y secuencia | 01, 02, 03 |
| B. Cada comercio decide | 01, 02, 03 |
| C. Pedidos desde el celular hasta caja | 01 |
| D. Autoría de la venta y oportunidades comparables | 01, 03 |
| E. Rankings y campañas de clientes | 02 |
| F. Equipo, incentivos y comisiones | 03 |
| G. Integridad, relación con los asistentes y mantenimiento | 01, 02, 03, 06, 08 |
| H. Pruebas de aceptación adicionales y obligatorias | 01, 02, 03, 08, 09 |
| 6. Contrato común de conversación y seguridad | 04, 05, 06, 08 |
| 7. Aprendizaje comprobable | 07 |
| A. Hábitos y anomalías por establecimiento | 07 |
| B. Correcciones humanas, sensores y calidad | 07 |
| C. Modelos visuales locales | 07 |
| D. Ciclo de vida y reversión | 07 |
| 8. Experiencia de uso y operación | 01, 02, 03, 04, 05, 06, 07, 08, 09 |
| 9. Criterios de cierre y pruebas obligatorias | 01, 02, 03, 04, 05, 06, 07, 08, 09 |
| 10. Entrega profesional | 01, 02, 03, 04, 05, 06, 07, 08, 09 |

## Ampliación de alcance

La etapa 07 incluye los diez requisitos A01 a A10 además de A a D. Las etapas 08 y 09 integran y revalidan el conjunto. Las tres revisan y corrigen brechas previas en su propia rama. El mandato histórico queda intacto.
