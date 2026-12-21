# Revisión de las nueve fases de Security

**Decisión recomendada**. Continuar en laboratorio. El trabajo llegó desde la portátil y hay pruebas que respaldan su integración. Quedan requisitos sin demostrar y controles que fallan. No usar este resultado para prometer un servicio en producción.

## Qué se recibió

- Comparé la rama publicada origin/codex/release-validation con la copia local. Ambas apuntaban a afcf975831b908f751139e9c645688f7bb093195. El alcance se limita a lo publicado. No puedo ver trabajo sin subir de otra máquina.
- La revisión está en D:/proyectos/Security-Audit, rama codex/desktop-release-audit. La carpeta anterior sigue en codex/desktop-rtx4060. No modifiqué el código ni publiqué cambios.
- El punto de comparación anterior a las personalizaciones es aa063a28da370fd4ef6951ed36f22256fec2be2a. Su hijo b0c13d07b994d188eb19862dfce6f49ee99b9a3b ya incluye cambios propios y sigue siendo la referencia estable. Desde el original hay 152 commits, 309 archivos afectados, 68.337 líneas agregadas y 151 eliminadas. Hay 27 commits desde bb37ed9c4. El control git diff --check sobre ese último tramo pasó.
- Comparé los 13 textos del paquete de continuidad con los originales disponibles en esta PC, incluidos los nueve prompts. Coinciden al normalizar finales de línea y marca de codificación. En los objetos Git, 12 de 13 hashes no reproducen el manifiesto original byte por byte. Conservar el manifiesto y agregar una comprobación explícita para la representación versionada.

## Qué se pudo verificar en esta PC

Usé una extracción limpia del commit, dependencias separadas y datos de prueba. Las suites se superponen. No sumarlas como pruebas únicas.

| Control | Resultado |
| --- | --- |
| Python 3.11, unittest discover -s commercial/tests | 183 pasaron en 130,697 s. Banco de 40 preguntas de personal con p95 de 17,41 ms en el ensayo local |
| unittest discover -s sensors -t . | 22 pasaron en 3,698 s tras instalar las dependencias de validación que faltaban |
| commercial/web | Compilaron administración y portal. Pasaron idiomas, lint y las 69 pruebas de navegador en unos dos minutos |
| Ruff y mypy estricto con follow-imports=silent | Pasaron para el alcance comercial, sensores y local_ai.py. mypy informó 86 archivos |
| web de Frigate | Compiló con advertencia de tamaño de paquetes. El control node e2e/scripts/lint-specs.mjs detectó 20 errores en 50 archivos revisados |
| Especificación de API | generate_api_auth_spec.py --check pasó en Linux |
| Integración Linux | Pasaron 462 pruebas en 347,939 s, los 30 módulos indicados en platform-integration.md. Coincide el total de la portátil en release-validation.md, que registró 102,755 s. |

La primera ejecución Linux con disco virtual se interrumpió tras demoras de escritura y una marca de error sin diagnóstico final. La repetición completa usó la misma imagen ghcr.io/blakeblackshear/frigate:aa063a2, código de afcf97583, sin red, 2 CPU, límite de 3 GiB y /tmp en memoria de hasta 1 GiB. No se cambió ningún umbral de las pruebas. Los tiempos no permiten comparar rendimiento de las dos máquinas ni certificar persistencia física. No repetí grabación de campo ni abrí cámaras reales.

## Lectura por fase

| Fase | Evidencia y límite |
| --- | --- |
| 01. Pedidos móviles | El flujo comercial se prueba con datos simulados. Falta validar operaciones reales y conciliación independiente antes de producción. |
| 02. Incentivos de clientes | Hay pruebas de reglas comerciales. Validar presupuestos, devoluciones y consentimiento en el comercio concreto. |
| 03. Incentivos de empleados | Hay pruebas de atribución e incentivos. Una cámara no demuestra quién hizo una venta. Probar disputas, correcciones y turnos con operadores. |
| 04. IA local | Se puede usar la vía determinista. El cierre de la portátil no acredita inferencia generativa con pesos aprobados ni coexistencia con grabación y GPU en esta máquina. |
| 05 y 06. Asistentes de seguridad y comercio | Existen rutas y bancos de preguntas. Responder con herramientas y datos locales no demuestra calidad conversacional de un modelo real. |
| 07. Aprendizaje | Hay evaluación y mecanismos de revisión. No está demostrado que todas las áreas mejoren automáticamente. A01 depende de históricos adecuados. A02 perdió un pico breve al reducir falsos avisos. A08 usa geometría sintética y A09 mide cobertura retrospectiva. Ver también A05 abajo. |
| 08. Integración | Hay pruebas combinadas y antecedentes de recuperación. No repetí con equipamiento de cliente las caídas, restauración ni coexistencia sostenida. |
| 09. Validación | El propio cierre admite laboratorio local y retiene piloto y producción. No hay aprobación comercial implícita por completar la secuencia. |

## Hallazgos para el siguiente trabajo

1. **Mapa de calor A05**. Comparar docs/commercial-platform/continuation-pack/07-adaptive-learning.md, línea 35, con commercial/insights/report.py alrededor de 209 y commercial/web/src/Insights.tsx alrededor de 466. La matriz muestra entradas por día y hora y ajusta el máximo a los datos de cada vista. Hay tasas normalizadas en una tabla aparte. No queda demostrado un mapa espacial comparable por zona o celda con tiempo cubierto y máscaras. En una base desechable de test_insights, con cruces a cero y diez muestras, y en un día sin registros, la colección heat quedó vacía en ambos casos. Las muestras por sí solas no certifican cobertura. Probar por separado cero con cobertura verificada, falta de cobertura, muestra insuficiente y movimiento positivo.
2. **Control global de pruebas web**. Reproduje los 20 diagnósticos ya registrados en release-validation.md. Faltan 14 etiquetas de cobertura móvil, hay 5 esperas fijas y una aserción que puede pasar sin verificar el contenido. Repetí el control en aa063a28d. Los 20 diagnósticos son idénticos, con 48 archivos revisados en la base y 50 ahora. Son deuda heredada, no 20 regresiones funcionales. Corregir los casos y ejecutar las pruebas afectadas, sin silenciar el control.
3. **Experiencia real**. Playwright cubrió escritorio claro, tableta y móvil oscuro. Eso no equivale a comparar cada vista con Frigate original, cruzar cada tamaño con ambos temas, usar lector de pantalla ni observar a una persona nueva. El prompt exige esas comprobaciones y separa las que necesitan participantes.
4. **Salida a campo**. Antes del piloto hacen falta autorización del sitio, operadores capacitados, cámaras y sensores reales, accesibilidad, privacidad, retención, temperatura, almacenamiento y simulacros de recuperación. Antes de producción se suman un piloto satisfactorio, pruebas prolongadas, conciliación independiente, soporte, reversión, licencias y procedencia de artefactos. Ver docs/commercial-platform/release-validation.md en la tabla de decisiones y docs/commercial-platform/implementation-sequence.md en la matriz A a A10.

Esta revisión es una verificación dirigida de integración y de diferencias de alcance. No es una inspección manual de cada línea, una ejecución de toda la suite upstream ni una certificación del sistema. El prompt adjunto pide recorrer los documentos completos, demostrar cada requisito y corregir lo reproducible en otra rama.

