# The dashboard, the pipeline commands and LaTeX for the PDFs. `apply` is not for the container: it fills forms in a browser on your own desktop.
FROM python:3.12-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends lmodern texlive-latex-base texlive-latex-recommended texlive-latex-extra texlive-fonts-recommended \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY *.py *.example.yaml ./
COPY web ./web

RUN useradd --create-home jobbot && mkdir data data-demo && chown jobbot data data-demo
USER jobbot
ENV PYTHONUNBUFFERED=1
EXPOSE 8765

# Inside the container the server must listen on 0.0.0.0. Publish the port to your own computer only: -p 127.0.0.1:8765:8765
CMD ["python", "webapp.py", "--no-browser", "--host", "0.0.0.0"]
