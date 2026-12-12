FROM python:3.12-slim
RUN pip install --no-cache-dir pymongo==4.11.3
COPY observer.py /observer.py
USER 65534:65534
ENTRYPOINT ["python", "-u", "/observer.py"]
