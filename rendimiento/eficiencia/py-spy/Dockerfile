# Imagen auxiliar para perfilar collaboration-api con py-spy (P4 · Increase efficiency).
# Corre como contenedor aparte que comparte el espacio de procesos de la réplica
# (--pid=container:<réplica> --cap-add SYS_PTRACE): no se modifica la imagen de la API.
FROM python:3.12-slim
RUN pip install --no-cache-dir py-spy==0.4.0
ENTRYPOINT ["py-spy"]
