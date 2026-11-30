FROM python:3.11-slim

WORKDIR /app

# Install NLTK data at build time to avoid runtime downloads
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && \
    python -c "import nltk; nltk.download('stopwords'); nltk.download('punkt'); nltk.download('punkt_tab'); nltk.download('wordnet')"

COPY . .

EXPOSE 5002

# Served by gunicorn, not Flask's own development server: that server is
# single-process, unsupervised and documented as unfit for production use.
#
# One worker, several threads: the pickled models are the bulk of the memory
# here and a second worker would load its own copy of each. --preload loads them
# once in the master before the fork, which is also what gives every worker the
# same generated session key.
CMD ["gunicorn", "--bind", "0.0.0.0:5002", \
     "--workers", "1", "--threads", "4", "--worker-class", "gthread", \
     "--timeout", "60", "--graceful-timeout", "30", "--preload", \
     "--access-logfile", "-", "--error-logfile", "-", \
     "Vulnerability_Score_Prediction:app"]
