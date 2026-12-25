# Propuestas de producto para revisar

Nada de esto está implementado, salvo lo que se indica como parcial. El estado
de la auditoría está en [README.md](README.md).

**Origen de cada propuesta**

- **Requisito:** figura en tus encargos o en la documentación del proyecto.
- **Necesidad:** no está pedida, pero sin ella un objetivo documentado no se cumple.
- **Sugerencia:** idea opcional. Descartarla no deja nada roto.

## Estado de lo que existe

| Funcionalidad | Estado | Qué le falta |
| --- | --- | --- |
| Grabación, detección y revisión de video | Completa, heredada de Frigate | Prueba en el equipo final |
| Reglas de intrusión, vidrio y audio | Parcial | Solo se configuran editando un archivo |
| Incidentes y escalamiento | Parcial | Pantalla, responsables y entrega confiable |
| Sensores | Laboratorio | Entrada de dispositivos reales |
| Caja, devoluciones y cierre | Completa con datos ficticios | Ensayo en un local |
| Clientes, puntos y portal | Completa con datos ficticios | Instalación en el teléfono y navegación |
| Pedidos móviles y atribución | Completa con datos ficticios | Avisos al vendedor |
| Campañas y premios | Parcial | Confirmaciones de entrega y paso a uso real |
| Equipo e incentivos | Ensayo | Paso a uso real y revisión laboral |
| Afluencia y ocupación | Parcial | Validar el conteo en un local |
| Importación desde otra caja | Simulación | Un proveedor real |
| Asistentes de consulta | Parcial | Responden por reglas, sin modelo de lenguaje aprobado |
| Aprendizaje | Laboratorio | Solo acepta casos simulados |

"Completa con datos ficticios" significa que el recorrido existe y sus pruebas
pasan. No significa que se haya usado en un comercio.

## Coherencia del conjunto

- **La separación funciona.** Cada mitad opera sin la otra y no comparten permisos.
- **Seguridad detecta mejor de lo que atiende.** Hay reglas, estados e historial,
  pero la persona que debe responder no tiene dónde hacerlo en la web.
- **Comercio tiene mucha amplitud y poca salida a uso real.** Varias funciones
  siguen rotuladas como ensayo y nada indica qué falta para habilitarlas.
- **Los avisos son el punto débil común.** Las dos mitades generan hechos
  importantes que no siempre llegan a alguien.

## Crítico

### F01. Bandeja de incidentes en la web del grabador

- **Origen:** Requisito.
- **Qué falta:** una pantalla para ver incidentes, tomarlos, marcarlos como falsa
  alarma, resolverlos y ver o cambiar el modo armado. El chat permite consultarlos,
  pero no atenderlos. Hoy se responde por
  Telegram, por la llamada privada o llamando a la API.
- **Por qué importa:** la atención humana es el objetivo de la mitad de seguridad.
- **Beneficio:** atender desde la red local, incluso sin internet.
- **Dependencias:** la API existe. Conviene terminar antes F02.
- **Complejidad:** media.
- **Si no se hace:** sin Telegram ni central de voz, nadie puede responder en la práctica.

### F02. Entrega con estado real y alternativa

- **Origen:** Requisito. Parcial en su rama.
- **Qué falta:** mostrar si el aviso salió, falló o quedó incierto, y avisar
  cuando no llegó a nadie.
- **Por qué importa:** hoy "notificado" significa "programado".
- **Beneficio:** ninguna alarma perdida en silencio.
- **Dependencias:** ninguna.
- **Complejidad:** media, con la base ya escrita.
- **Si no se hace:** una intrusión puede figurar como avisada sin que nadie se entere.

### F03. Aviso cuando el equipo entero deja de responder

- **Origen:** Necesidad.
- **Qué falta:** una señal periódica hacia afuera, para que otro equipo avise si
  deja de llegar. Hoy el reinicio inesperado se registra recién cuando el equipo vuelve.
- **Por qué importa:** cortar la luz, cortar internet o llevarse el grabador anula
  todas las alertas a la vez. Las normas de transmisión de alarmas también
  contemplan vigilar el enlace.
- **Beneficio:** cubre el caso en que el sistema no puede avisar por sí mismo.
- **Dependencias:** un receptor fuera del local. Hay que elegir entre un equipo
  propio en otro lugar o un servicio externo, que recibiría solo un identificador.
- **Complejidad:** baja en el emisor, media con receptor propio.
- **Si no se hace:** el ataque más simple deja el local sin aviso.

## Importante

### F04. Responsables, turnos y suplentes

- **Origen:** Requisito.
- **Qué falta:** decidir quién atiende por horario y sede. La API exige ser
  administrador, hay un solo correo y la lista de llamadas es única.
- **Por qué importa:** el caso guía del encargo usa responsable, guardia y suplente.
- **Beneficio:** atender sin entregar permisos de administración.
- **Dependencias:** F01 y F02.
- **Complejidad:** alta.
- **Si no se hace:** se reparten cuentas de administrador o depende de una persona.

### F05. Reglas y canales desde la pantalla, con simulación

- **Origen:** Requisito.
- **Qué falta:** editar reglas, horarios y canales, y ver a quién le llegaría
  cada aviso antes de activarlo.
- **Por qué importa:** pediste administrarlo sin editar código.
- **Beneficio:** menos errores al activar y menos dependencia de un técnico.
- **Dependencias:** F04 y una única fuente de configuración.
- **Complejidad:** alta.
- **Si no se hace:** cada cambio de horario exige editar un archivo y reiniciar.

### F06. Incidentes por push, WhatsApp y SMS

- **Origen:** Requisito.
- **Qué falta:** el push actual avisa detecciones, no incidentes con su seguimiento.
- **Por qué importa:** es la primera etapa del caso guía.
- **Beneficio:** más rutas independientes.
- **Dependencias:** transporte común, F04 y evitar avisos duplicados. WhatsApp y
  SMS necesitan cuentas de proveedor.
- **Complejidad:** media para push, alta con todos los canales.
- **Si no se hace:** el aviso depende de Telegram, correo, webhook o voz.

### F07. Conservar el video de cada incidente

- **Origen:** Necesidad.
- **Qué falta:** proteger la grabación del incidente. Hoy se borra con la
  retención general.
- **Por qué importa:** sin video, el historial pierde su evidencia principal.
- **Beneficio:** material disponible para una denuncia o un seguro.
- **Dependencias:** las exportaciones y casos que Frigate ya tiene, y un límite de espacio.
- **Complejidad:** media.
- **Si no se hace:** un incidente revisado tarde puede no tener imágenes.

### F08. Cámara tapada, movida o desenfocada

- **Origen:** Necesidad. La categoría está declarada, pero sin detección.
- **Qué falta:** comparar la imagen con una referencia y pedir revisión.
- **Por qué importa:** una cámara tapada sigue figurando como conectada.
- **Beneficio:** detecta una pérdida de cobertura que hoy no se ve.
- **Dependencias:** existe una comparación en el laboratorio. Requiere medir
  falsas alarmas con cambios de luz.
- **Complejidad:** media.
- **Si no se hace:** se puede anular una cámara sin aviso.

### F09. Paso controlado de ensayo a uso real

- **Origen:** Necesidad, basada en condiciones ya documentadas.
- **Qué falta:** mostrar por función si está en ensayo o habilitada, qué condición
  falta y quién la aprobó.
- **Por qué importa:** el producto pretende instalarse y venderse, pero varias
  funciones dicen "solo ficticio" sin un camino para salir de ahí.
- **Beneficio:** evita usar por error algo no validado y ordena el piloto.
- **Dependencias:** definiciones tuyas y revisión legal y laboral.
- **Complejidad:** media.
- **Si no se hace:** o no se usa nunca, o se usa sin control.

### F10. Ventas desde la caja que el comercio ya usa

- **Origen:** Requisito, sujeto a un proveedor real.
- **Qué falta:** una conexión o archivo de un sistema concreto. Hoy hay planillas
  y un formato simulado.
- **Por qué importa:** el producto no reemplaza la caja fiscal.
- **Beneficio:** puntos y reportes sin cargar cada venta dos veces.
- **Dependencias:** saber qué sistema usa el primer comercio y tener acceso autorizado.
- **Complejidad:** media con planilla fija, alta con conexión directa.
- **Si no se hace:** doble carga, que muchos comercios no van a sostener.

### F11. Copias automáticas y verificadas

- **Origen:** Necesidad. La recuperación manual está documentada.
- **Qué falta:** programar copias de las dos bases, guardarlas fuera del equipo,
  probarlas y avisar si fallan.
- **Por qué importa:** ventas, puntos e incidentes viven en un solo equipo.
- **Beneficio:** una falla de disco no termina con el negocio.
- **Dependencias:** destino de las copias y custodia de claves.
- **Complejidad:** media.
- **Si no se hace:** la recuperación depende de que alguien recuerde un comando.

### F12. Instalación y actualización guiadas

- **Origen:** Requisito.
- **Qué falta:** un instalador que genere la configuración, registre ambos
  servicios, compruebe el resultado y permita volver atrás.
- **Por qué importa:** se instala empresa por empresa.
- **Beneficio:** instalaciones iguales y soporte más barato.
- **Dependencias:** definir el sistema operativo soportado y F11.
- **Complejidad:** alta.
- **Si no se hace:** cada instalación es artesanal.

### F13. Avisos comerciales completos

- **Origen:** Requisito. Ya estaba en las etapas 5 y 6 aprobadas.
- **Qué falta:** recibir confirmaciones y bajas de los proveedores, avisar por
  Telegram y cubrir hechos como un pedido devuelto.
- **Por qué importa:** un premio que no se comunica no se retira.
- **Beneficio:** estado real y bajas respetadas.
- **Dependencias:** transporte común y cuentas de proveedor.
- **Complejidad:** alta.
- **Si no se hace:** una baja pedida al proveedor puede no registrarse acá.

## Recomendado

### F14. Portal del cliente instalable en el teléfono

- **Origen:** Necesidad.
- **Qué falta:** el archivo que permite instalarlo como aplicación. En iPhone, el
  push web exige agregar el sitio a la pantalla de inicio.
- **Por qué importa:** el portal ya ofrece push como canal.
- **Beneficio:** push utilizable en iPhone y acceso directo al QR.
- **Dependencias:** dirección HTTPS estable y prueba en un iPhone.
- **Complejidad:** baja.
- **Si no se hace:** parte de los clientes elige un canal que no les funciona.

### F15. Corregir falsas alarmas reales

- **Origen:** Requisito parcial.
- **Qué falta:** aceptar correcciones de incidentes reales, mostrar falsas alarmas
  por regla y sugerir ajustes que apruebe una persona.
- **Por qué importa:** demasiados avisos falsos hacen que se ignoren los verdaderos.
- **Beneficio:** reglas que mejoran con evidencia.
- **Dependencias:** F01 y F05.
- **Complejidad:** media.
- **Si no se hace:** el aprendizaje queda en laboratorio.

### F16. Sensores físicos

- **Origen:** Requisito sujeto a autorización y equipos.
- **Qué falta:** una entrada autenticada para contactos de puerta o detectores.
- **Por qué importa:** confirman lo que ve la cámara y cubren puntos ciegos.
- **Beneficio:** menos falsas alarmas.
- **Dependencias:** elegir un modelo y probarlo.
- **Complejidad:** alta.
- **Si no se hace:** el producto sigue sirviendo solo con cámaras.

### F17. Resumen diario para el dueño

- **Origen:** Sugerencia.
- **Qué falta:** un resumen de ventas, diferencias de caja y pendientes, y otro
  separado de incidentes y salud del equipo.
- **Por qué importa:** el dueño no siempre está frente al panel.
- **Beneficio:** detecta temprano lo que quedó sin atender.
- **Dependencias:** F13 y F02.
- **Complejidad:** baja.
- **Si no se hace:** hay que entrar a revisar cada pantalla.

### F18. Modelo de lenguaje local aprobado

- **Origen:** Requisito sujeto a licencia y equipo.
- **Qué falta:** elegir y medir un modelo que conviva con la grabación.
- **Por qué importa:** hoy los asistentes entienden preguntas por reglas.
- **Beneficio:** preguntas más libres con las mismas cifras verificadas.
- **Dependencias:** licencia, memoria de video y pruebas.
- **Complejidad:** alta.
- **Si no se hace:** siguen disponibles las consultas guiadas.

## Opcional

### F19. Ir al video desde una devolución o anulación

- **Origen:** Sugerencia.
- **Qué falta:** un enlace a la cámara y hora de la caja, abierto con la sesión
  propia del grabador. Comercio no recibiría imágenes ni permisos de cámara.
- **Por qué importa:** es el punto natural de unión entre las dos mitades, y los
  proveedores de prevención de pérdidas lo ofrecen.
- **Beneficio:** aclarar diferencias. Es el mayor diferencial posible.
- **Dependencias:** relojes sincronizados, F07 y revisión laboral, porque muestra
  a empleados.
- **Complejidad:** media.
- **Si no se hace:** la búsqueda se hace a mano.

### F20. Informe exportable de un incidente

- **Origen:** Sugerencia.
- **Qué falta:** un archivo con cronología, responsables, video y huella de integridad.
- **Por qué importa:** facilita entregar evidencia a terceros.
- **Beneficio:** ahorra armarlo a mano.
- **Dependencias:** F07.
- **Complejidad:** baja a media.
- **Si no se hace:** se exportan las partes por separado.

### F21. Vista de varios locales

- **Origen:** Sugerencia.
- **Qué falta:** salud e incidentes de varias instalaciones en una pantalla.
- **Por qué importa:** solo sirve a dueños con más de un grabador.
- **Beneficio:** supervisión centralizada.
- **Dependencias:** F03 y acceso remoto seguro.
- **Complejidad:** alta.
- **Si no se hace:** se entra a cada instalación.

## Lo que no propongo

Stock completo, facturación fiscal, liquidación de sueldos, reconocimiento facial
de clientes, llamadas a emergencias ni un servicio central obligatorio. Están
excluidos por el proyecto y no hacen falta para su propósito.

## Plan actualizado

Una rama por fila. Las etapas 1 y 2 están terminadas.

| Orden | Rama | Contenido | Cambio respecto del plan aprobado |
| --- | --- | --- | --- |
| 3 | `fix/security-alert-delivery` | F02 | Continúa |
| 4 | `feature/security-incident-inbox` | F01 | Nueva |
| 5 | `feature/incident-evidence` | F07 | Nueva |
| 6 | `refactor/notification-transport` | Contrato común | Era la 4 |
| 7 | `feature/installation-heartbeat` | F03 | Nueva |
| 8 | `feature/notification-callbacks` | F13, primera parte | Era la 5 |
| 9 | `feature/unified-notifications` | F13, segunda parte | Era la 6 |
| 10 | `feature/security-responders` | F04 | Nueva |
| 11 | `feature/security-incident-channels` | F06 | Nueva |
| 12 | `feature/security-rule-editor` | F05 | Nueva |
| 13 | `feature/commercial-navigation` | Interfaz, F09 y F14 | Era la 7, ampliada |
| 14 | `chore/operations-docs` | F11, F12 y documentación | Era la 8, ampliada |
| 15 | `feature/camera-tamper` | F08 | Nueva |
| 16 | `feature/alarm-feedback` | F15 | Nueva |
| 17 | `feature/owner-summary` | F17 | Nueva |

Esperan algo externo: F10 (comercio y sistema de caja), F16 (equipos) y F18
(licencia y modelo). F19, F20 y F21 quedan fuera hasta que los pidas.
