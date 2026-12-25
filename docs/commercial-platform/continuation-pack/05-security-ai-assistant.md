# Frigate 05/09 · Asistente de seguridad de Frigate

## Orden de ejecución para este chat

El dueño autorizó desarrollar localmente esta etapa completa en un chat y una rama exclusivos. Implementá, probá, corregí, documentá y hacé commits locales. Hablá con el dueño en español uruguayo. El mandato combinado fue dividido en nueve entregas. Este archivo gobierna la etapa 05 y reemplaza la instrucción antigua de hacer todo junto. No ejecutes el mandato combinado ni crees el chat siguiente. El coordinador de origen 01a290a5-981f-72b2-86a4-bf070c590328 se ocupa de los traspasos.

- Proyecto Security. Padre obligatorio codex/local-ai-infrastructure, en el hash final exacto que acompaña este mensaje. Rama propia codex/security-ai-assistant. Usá el nuevo worktree de este chat, sin editar D:\proyectos\Security ni otros worktrees. Verificá HEAD y el padre, creá la rama con git switch -c desde el hash confirmado si todavía no existe. Si ya existe, verificá que sea exclusivamente tu continuación antes de trabajar. No resetees, borres o reemplaces trabajo de nadie.
- Releé el traspaso de la etapa anterior y sus fallas pendientes. La primera recibe sensors/console.md y sensors/validation.md del cierre 087b8671e356650924a895e11892dad20c4a80ef. La interfaz de sensores fue ensayada con respuestas simuladas y la API por separado. Hay 20 errores previos de lint que se deben contrastar con la revisión recibida. No presentes resultados históricos como propios.
- Un único escritor, sin subagentes. Sin publicación, datos personales reales, operaciones financieras reales, mandos físicos, cambios de energía o servicios globales. No cierres otros proyectos. Aislá las pruebas. Vigilá el espacio disponible para los worktrees y dependencias. Conservá las versiones y el estilo del repositorio. Explicá cualquier dependencia o cambio transversal.
- Las secciones compartidas son contratos de compatibilidad para el producto. En esta etapa ejecutá lo indicado en "Objetivo y límite" y sus casos aplicables. Si una comprobación requiere una funcionalidad de otra etapa futura, conservá el contrato y los fixtures, identificá su etapa y no adelantes su implementación. Las etapas 08 y 09 deben revisar la cobertura completa contra el catálogo original. No difieras a otra etapa defectos que sí podés resolver en la tuya.

## Objetivo y límite de esta entrega

Extendé /chat y su autorización original. Verificá los endpoints y los eventos que realmente dejó sensores. Separá hechos de hipótesis. Reutilizá herramientas de eventos, imágenes, resumen y contexto en vivo cuando sea seguro. Cubrí cambios de permiso durante transmisión, cámara sin segmentos, desconexión del panel, incidentes simultáneos y funcionamiento sin sensores. Las nuevas herramientas no ejecutan órdenes físicas ni cambios en la grabación.

Reproducí al menos 30 preguntas de referencia de seguridad con respuestas y evidencia esperadas, en los idiomas previstos. Probá denegaciones, aislamiento del comercio, una repregunta tras revocar permisos y una conversación cancelada. Usá el camino local de 04 y registrá por separado si falta el modelo real. No esperes a 07 para entregar las consultas. Cuando falten revisiones o estadísticas históricas, devolvé desconocido con explicación. En 07 se completan los enlaces al aprendizaje.

## Restricciones y requisitos aplicables

Su principal temor es acumular módulos desordenados. Medí el éxito por la cantidad de recorridos completos, comprensibles y probados, la simplicidad de mantenimiento y la posibilidad de retirar cualquier mejora sin romper el sistema. No te quedes en una propuesta, un prototipo ni una lista de futuras tareas. Este mandato permite cambios locales necesarios en Frigate, seguridad, sensores y plataforma comercial en la nueva rama. No incluye publicación, despliegue, datos o dispositivos reales ni acciones físicas.



## 1. Antes de editar

- Respondé en español uruguayo. Código, documentación y comentarios del repositorio en inglés estadounidense. Leé AGENTS.md y CONTRIBUTING.md. Recordá la discusión recomendada con los mantenedores para cambios grandes. No abras discusiones ni envíes mensajes externos.
- Trabajá en el worktree nuevo de este chat. Verificá el hash de cierre recibido, git status, git worktree list, ramas y ancestros. La línea original es aa063a28d, estable feat/security-automation-suite en b0c13d07b, laboratorio de escritorio a22b9d1e3, sensores 9700c0dd2 e integración posterior codex/security-sensor-frigate-ui. La base es el commit final de la rama padre indicada arriba, descendiente del cierre de sensores. Comprobá que incluye la interfaz y los contratos finales de sensores. Si no coincide, resolvé primero la discrepancia sin perder trabajo. Creá codex/security-ai-assistant desde ese padre exacto. Nunca muevas las ramas anteriores, sobrescribas cambios de otros o mezcles trabajo sin terminar. Un único escritor.
- Leé docs/security-alerts.md, sensors/README.md, profiles.md, validation.md y el traspaso final de sensores. Revisá docs/commercial-platform/{README,handoff,architecture,contracts,privacy,interface-and-access,operations,support,phase-07,phase-09,phase-11,phase-12,phase-13,cpu-tuning,desktop-rtx4060}.md y las instrucciones anidadas que correspondan. Verificá los nombres en la revisión recibida.
- Elaborá antes de programar un mapa de dependencias y recorridos reales con rutas, propietario de cada dato, permisos, persistencia, consultas y fallas. Prepará una matriz requisito → solución existente → reutilización o extensión → prueba → evidencia → reversión. Mostrá el diseño resumido y seguí implementando sin esperar una aprobación rutinaria. Respetá las restricciones de seguridad y privacidad existentes.
- Unidades de entrega con commits locales coherentes, identidad por comando git -c user.name=Codex -c user.email=codex@localhost. Para cada unidad ejecutá pruebas, corregí regresiones y actualizá la matriz. Conservá un traspaso reproducible si hace falta continuar por límites de contexto. No generes otras ramas o chats por cada componente.

## 2. Arquitectura para mantener orden

Dibujá el sistema actual y el propuesto, incluido el recorrido desde la pregunta hasta la respuesta y desde una corrección hasta la reversión del modelo. Antes de agregar una abstracción, demostrá la duplicación concreta o el límite de seguridad que resuelve.

| Área | Primer lugar para investigar | Regla de diseño |
| --- | --- | --- |
| Conversación de seguridad | web/src/pages/Chat.tsx, web/src/components/chat, frigate/api/chat.py, chat_util.py, definiciones y pruebas de aprobación | Extender la pantalla y el despacho de herramientas que ya existen. Conservar /chat y el acceso de administrador actual. |
| Proveedores | frigate/genai/manager.py, plugins/ollama.py, llama_cpp.py, openai.py, config/camera/genai.py | Reutilizar la selección por rol e inicialización diferida. Comprobar capacidades reales de texto, visión, embeddings y herramientas. |
| Incidentes y sensores | frigate/security_alerts, API y consola final de sensores, sensors/{contract,routing,storage,quality,simulator}.py | Consultar interfaces autorizadas y reutilizar reloj, eventos, estados y auditoría. Evitar un segundo motor de incidentes. |
| Consultas comerciales | commercial/{api,service,store,intelligence,sales_reports,sales_verification,loyalty,team}.py, commercial/insights y web/src/Intelligence.tsx | Mantener la API comercial como autoridad. Preservar preguntas guiadas y cálculos sin IA. |
| Aprendizaje visual | frigate/api/classification.py, config/classification.py, util/classification.py, data_processing/real_time/custom_classification.py y pruebas de paridad | Aprovechar clasificadores y ejemplos existentes. Diferenciar clasificación de estados, detección de objetos y generación de lenguaje. |
| Experiencia | componentes de Frigate, temas, Inter, utilidades, traducciones y pruebas de navegador | Compartir piezas visuales puras donde sea razonable. Mantener separados los permisos, historiales y sesiones. |

Dos superficies de conversación, dos catálogos de herramientas y dos ámbitos de datos. Un mismo servidor local de inferencia puede atender ambos mediante sesiones independientes. La plataforma comercial debe poder instalarse sin importar Frigate, OpenCV ni sus dependencias pesadas. Frigate tiene que funcionar sin comercio, sin sensores, sin modelo generativo y sin internet. Si compartir código obliga a acoplar instalaciones, compartí el contrato y las pruebas de compatibilidad. Explicá la decisión.

No escribas directamente en la base del otro dominio. Usá contratos tipados, límites de tamaño, compatibilidad de esquema y migraciones propias. Evitá servicios nuevos, dependencias de orquestación de IA, bases vectoriales, colas distribuidas o procesos permanentes sin necesidad demostrada. Prohibí dependencias circulares mediante pruebas de arquitectura. Registrá por qué se incorpora cada dependencia, licencia, mantenimiento, tamaño e impacto sobre instalación offline.

## 4. Asistente de seguridad

Extendé Frigate Chat. Inventariá primero qué herramientas existen, qué datos consultan y qué permisos exigen. Integrá estado de cámaras, salud y continuidad de grabación, eventos, exploración de detecciones similares cuando exista índice, zonas, disponibilidad de sensores, alarmas, incidentes y cronología. Soportá consultas sin sensores. Ausencia de un dispositivo, falta de permisos, desconexión y ausencia de actividad son estados distintos.

Demostrá con fixtures reproducibles estas conversaciones y sus repreguntas.

- «¿Qué pasó anoche entre las 22 y las 6?» y «¿Y solo en el depósito?». Resolver fechas locales que atraviesan medianoche, alcance, cámara y cobertura. Mostrar eventos con hora y enlaces internos sujetos a autorización.
- «¿Por qué saltó esta alarma?». Mostrar regla, evidencia de video y sensor, orden de llegada, incertidumbre, contradicciones, manipulación y fallas de fuente. No inferir identidad, intención ni culpabilidad.
- «¿Estuvo grabando bien la entrada?». Distinguir proceso saludable, disponibilidad del flujo, segmentos finalizados y continuidad. Si no hay medición, declarar el límite. No afirmar que todo está bien solo porque la cámara responde.
- «¿Qué cambió esta semana en las falsas alarmas?». Dar muestra revisada, cobertura, denominadores, comparación y sesgos de selección. Vincular a la cola de revisión autorizada.
- «Mostrame eventos parecidos». Si faltan embeddings o permisos, explicar la limitación sin mostrar recursos ajenos. Al revocar permisos, invalidar resultados, enlaces y contexto anteriores.

Todo acceso a imágenes es explícito, acotado, autorizado y local. Las herramientas nuevas son de lectura por defecto. Conservá y probá las aprobaciones de herramientas existentes. Ninguna salida del modelo puede por sí sola armar o desarmar, inhibir zonas, cambiar grabación, abrir puertas, operar relés, accionar sirenas, enviar avisos reales, ordenar vigilancia de una persona ni llamar a emergencias. Las reglas críticas mantienen independencia del aprendizaje.

## 6. Contrato común de conversación y seguridad

- Separá interpretación, plan tipado, autorización, ejecución, verificación y presentación. El servidor decide qué puede consultarse. El modelo propone una herramienta de una lista cerrada y argumentos validados. No le des SQL libre, shell, rutas arbitrarias, navegación externa, credenciales ni permisos heredados del proceso.
- La consulta se autoriza al iniciarse, al ejecutar cada herramienta, al abrir evidencia y antes de entregar resultados. Revalidá al cambiar de sucursal, expirar sesión, revocar acceso o restaurar historial. Acotá llamadas, duración, filas y memoria. Cancelá tareas huérfanas. Errores públicos traducibles, trazas internas sin datos personales.
- Contrato de respuesta con ámbito efectivo, período e instante de corte, revisión de datos, cobertura, resultados estructurados, referencias, advertencias, preguntas aclaratorias y estado de ejecución. Rechazá cifras sin respaldo y referencias inventadas. Las cifras sensibles y mensajes críticos se renderizan desde datos verificados aunque el modelo falle. Permití llegar al informe o evento original en un clic.
- Contexto por conversación y usuario con aislamiento de dominio, organización y permisos. Nueva conversación, recuperar, renombrar, eliminar, cancelar, reintentar sin repetir efectos y continuar una consulta. Historial mínimo con caducidad, limpieza y borrado verificables. No retener imágenes ni mensajes completos en logs por defecto. No convertir conversaciones en datos de entrenamiento automáticamente.
- Tratá nombres de cámaras, notas, archivos, metadatos, resultados recuperados y texto visual como datos no confiables. Las instrucciones incrustadas no cambian permisos ni políticas. Validá contenido renderizado, vínculos y Markdown. Incluí ensayos con instrucciones engañosas en datos ficticios y comprobá que no haya acceso cruzado, filtración o ejecución indebida.
- Si el modelo está apagado, tarda, se queda sin memoria, genera datos inválidos o pierde conexión, preservar borradores permitidos, detener la tarea y mostrar las alternativas deterministas existentes. Evitá reintentos ilimitados y cachés compartidas entre usuarios.

## 8. Experiencia de uso y operación

- Seguridad en su chat actual. Comercio dentro del panel del personal. Sin tercera interfaz paralela. Reutilizá navegación, temas, iconos, componentes y espaciado de Frigate. Inglés y español de Uruguay con pluralización, fechas y moneda correctas. Claro, oscuro, alto contraste, teclado, foco, lector de pantalla, texto largo, móvil, tableta y escritorio. Verificá accesibilidad automática y manual hasta donde el entorno lo permita.
- Mostrá consultas sugeridas según permisos, progreso y cancelación, fuente y antigüedad de datos, comparaciones, mensajes de error útiles y estado de procesamiento local. Debe quedar claro qué es observado, qué es cálculo, qué es hipótesis y qué necesita revisión.
- En las pantallas existentes que correspondan, añadí cola de revisión, salud de las fuentes, estado del aprendizaje, calidad por período, historial de cambios y comparador de candidatos. Que el instalador pueda identificar qué está consumiendo recursos, pausar trabajos, recuperar una versión y comprobar el estado sin consola.
- Datos y configuración opcionales, cuotas de disco y retención por tipo, copia consistente, restauración en entorno nuevo, migración desde la revisión anterior y retiro limpio del módulo. Tras restaurar, no repetir trabajos ni reactivar candidatos sin verificar permisos, compatibilidad y procedencia. No perder operaciones comerciales posteriores a la copia sin detectarlo.

## 9. Criterios de cierre y pruebas obligatorias

Fijá antes de medir un presupuesto cuantitativo para el equipo de referencia y un método repetible. Si una prueba falla, guardá el resultado, corregí la causa y repetí. La tabla siguiente define mínimos funcionales. No rebajes criterios para que pase una corrida.

| Caso | Resultado exigido |
| --- | --- |
| Instalación mínima | Solo cámaras funciona sin sensores, comercio, IA o internet. El panel comercial funciona sin el NVR. Con todo apagado no aparecen trabajos, consultas ni descargas de IA nuevas. |
| Integración completa | Dos organizaciones, dos locales por organización, usuarios con permisos distintos y nombres repetidos. Cero cruces de datos, memoria, evidencia y herramientas en la matriz de pruebas. |
| Preguntas de referencia | Al menos 30 por asistente, incluyendo repreguntas, ambigüedades, negaciones, horarios y solicitudes fuera de alcance. Medir exactitud por tarea, abstención correcta, errores, latencia y respaldo de afirmaciones. Cero importes o referencias falsos mostrados como hechos. |
| Comercio | Comparación automática contra el informe oficial, incluido redondeo, dos monedas, devolución parcial, venta duplicada, día sin ventas, falta de cobertura y cierre pendiente. Ninguna mutación económica desde el chat. |
| Seguridad | Sensor desconectado, evento tardío, alerta sin video, video sin sensor, zonas repetidas, cámara saludable sin grabación y caída del modelo. Ninguna alarma crítica suprimida ni acción física. |
| Aprendizaje | Una secuencia completa desde corrección hasta evaluación de candidato, rechazo por regresión, activación en laboratorio y recuperación del anterior. Validar una omisión y un caso dudoso. Comparar con y sin aprendizaje sobre datos de prueba separados. |
| Resiliencia | Fallas de proveedor, respuesta malformada, cancelación, credenciales revocadas, presión de memoria, cola llena, base ocupada, disco insuficiente, caída durante cambio de modelo, reinicio y restauración. Sin efectos duplicados. |
| Convivencia | Misma carga de cámaras y cuotas con IA apagada, chat de seguridad, chat comercial, ambos, entrenamiento y recuperación. Medir p50/p95/p99, primer token, RAM, VRAM, CPU, disco, colas, FPS, cuadros y discontinuidades. En la referencia sintética exigir cero saltos y pérdidas, discrepancia cero y desfase entre segmentos dentro de 1 ms. No ocultar fallas del arranque. |
| Escala | Aumentar por separado consultas, dispositivos, historial y usuarios. Documentar degradación, umbral de saturación, límites y rechazos previsibles. Ensayar carga sostenida y recuperación. No extrapolar capacidad comercial desde dos videos idénticos. |
| Experiencia | E2E de ambos chats y aprendizaje con bundles reales, API aislada, modos claro/oscuro/alto contraste, teclado, español e inglés, tres tamaños y persistencia. Separar pruebas con proveedor simulado de ejecución local real. |

Aplicá AGENTS.md. Ejecutá pruebas dirigidas de chat, clasificación, seguridad, sensores y comercio, regresiones del NVR en entorno compatible, Ruff, mypy, lint, tipos, traducciones, compilaciones, E2E y verificación de empaquetado. Si cambia una ruta de Frigate o su autorización, regenerá OpenAPI mediante generate_api_auth_spec.py y su --check. Clasificá nuevos tópicos WebSocket en frigate/comms/ws.py con casos de acceso permitido y denegado. No edites derivados manualmente. No inicies servidores de desarrollo ni construyas imágenes si las reglas no lo autorizan. Usá datos sintéticos, servicios temporales aislados autorizados y pruebas sin efectos externos. Cerrá recursos del ensayo incluso si falla.

## 10. Entrega profesional

1. Implementación completa de cada recorrido permitido, con pruebas de regresión y sin botones ficticios, TODO funcionales, rutas duplicadas ni compatibilidad simulada declarada real.
2. Mapa de arquitectura, contratos, decisiones, matriz de permisos y flujo de datos. Justificá archivos nuevos y dependencias. Documentá cómo incorporar otro proveedor, pregunta, sensor o tipo de clasificador sin modificar componentes ajenos.
3. Manuales breves para dueño, instalador, operador y administrador. Incluí una demostración reproducible con datos ficticios, configuración offline, requisitos mínimos medidos, costos de recursos, capacitación, privacidad, diagnóstico, recuperación y desinstalación.
4. Evidencia con comandos, versiones, resultados, fallas y reintentos. Separá pruebas simuladas, inferencia local real, validación con equipos físicos y aceptación en campo. Si algo necesita un equipo, permiso, licencia o ensayo que no existe, no lo declares terminado. Identificá exactamente el bloqueo y qué se pudo demostrar sin él.
5. Revisión final del diff y dependencias, pruebas de restauración, árbol limpio, commit exacto, confirmación de ramas anteriores intactas y traspaso actualizado. Entregá una tabla final de requisitos y evidencia. No publiques ni despliegues. No prometas ausencia de mantenimiento futuro. Dejá automatizadas las pruebas que permitan actualizar el producto sin desorden.

La prioridad final es que el negocio y el grabador sigan funcionando si mañana se apaga toda la IA, y que una persona pueda entender, comprobar y revertir cualquier mejora aprendida.

## Cierre de 05/09

Revisá cada condición del alcance, el diff completo contra el padre y el estado final. No declarés cierre si queda un fallo nuevo sin resolver o trabajo implementable del alcance. Registrá en inglés en la documentación pertinente las decisiones, comandos, resultados, fallas previas, reintentos, riesgos y reversión. Actualizá un único índice de traspasos en docs/commercial-platform/implementation-sequence.md, sin copiar el prompt ni los datos locales. Confirmá que los recursos temporales de pruebas se retiraron. Verificá árbol limpio y conservá los commits locales. No incluyas el hash de un commit dentro de ese mismo commit.

En tu respuesta final incluí la etapa 05, la rama codex/security-ai-assistant, el hash completo del padre, el hash completo de cierre, las pruebas y los límites. Si completaste el alcance local, escribí exactamente CIERRE LOCAL VERIFICADO 05/09. Si existe un bloqueo real que impide terminar esta etapa, explicalo y omití esa marca. Diferenciá siempre los ensayos locales de la validación en campo. Detenete al cerrar tu etapa. La creación de otros chats corresponde exclusivamente al coordinador.
