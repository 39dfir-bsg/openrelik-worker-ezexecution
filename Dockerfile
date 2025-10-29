# Use the official Docker Hub Ubuntu base image
FROM ubuntu:24.04

# Prevent needing to configure debian packages, stopping the setup of
# the docker container.
RUN echo 'debconf debconf/frontend select Noninteractive' | debconf-set-selections

# Install poetry and any other dependency that your worker needs.
RUN apt-get update && apt-get install -y --no-install-recommends \
    python3-pip \
    python3-poetry \
    p7zip-full \
    gpg-agent \
    tzdata \
    wget \
    unzip \
    apt-transport-https \
    software-properties-common \
    build-essential \
    pkg-config \
    python3-dev \
    && rm -rf /var/lib/apt/lists/*

# Update repository to add dotnet
RUN add-apt-repository ppa:dotnet/backports

RUN apt-get update \
    && apt-get install -y --no-install-recommends aspnetcore-runtime-9.0 \
    # Add your dependencies here
    && rm -rf /var/lib/apt/lists/*

# Configure poetry
ENV POETRY_NO_INTERACTION=1 \
    POETRY_VIRTUALENVS_IN_PROJECT=1 \
    POETRY_VIRTUALENVS_CREATE=1 \
    POETRY_CACHE_DIR=/tmp/poetry_cache

# Set working directory
WORKDIR /openrelik

# Copy project files
COPY . ./

# Install the worker and set environment to use the correct python interpreter.
RUN poetry install && rm -rf $POETRY_CACHE_DIR
ENV VIRTUAL_ENV=/app/.venv PATH="/openrelik/.venv/bin:$PATH"

# ----------------------------------------------------------------------
# Install EZ Tools Execution tools (PECmd, LECmd, AmcacheParser and AppCompatCacheParser)
# ----------------------------------------------------------------------
ENV PECMD_ZIP="PECmd.zip"
ENV LECMD_ZIP="LECmd.zip"
ENV AMCACHEPARSER_ZIP="AmcacheParser.zip"
ENV APPCOMPATCACHEPARSER_ZIP="AppCompatCacheParser.zip"

# Install .net 9 as Linux compatible
# Download the specified tool release using curl
RUN wget https://download.ericzimmermanstools.com/net9/PECmd.zip -O ${PECMD_ZIP} --no-check-certificate
# Unzip and clean up
RUN unzip ${PECMD_ZIP} -d /pecmd && rm ${PECMD_ZIP}

# Download the specified tool release using curl
RUN wget https://download.ericzimmermanstools.com/net9/LECmd.zip -O ${LECMD_ZIP} --no-check-certificate
# Unzip and clean up
RUN unzip ${LECMD_ZIP} -d /lecmd && rm ${LECMD_ZIP}

# Download the specified tool release using curl
RUN wget https://download.ericzimmermanstools.com/net9/AmcacheParser.zip -O ${AMCACHEPARSER_ZIP} --no-check-certificate
# Unzip and clean up
RUN unzip ${AMCACHEPARSER_ZIP} -d /amcacheparser && rm ${AMCACHEPARSER_ZIP}

# Download the specified tool release using curl
RUN wget https://download.ericzimmermanstools.com/net9/AppCompatCacheParser.zip -O ${APPCOMPATCACHEPARSER_ZIP} --no-check-certificate
# Unzip and clean up
RUN unzip ${APPCOMPATCACHEPARSER_ZIP} -d /appcompatcacheparser && rm ${APPCOMPATCACHEPARSER_ZIP}

# extracts contents to
# /pecmd/PECmd.dll
# /lecmd/LECmd.dll
# /amcacheparser/AmcacheParser.dll
# /appcompatcacheparser/AppCompatCacheParser.dll


# ----------------------------------------------------------------------

# Default command if not run from docker-compose (and command being overidden)
CMD ["celery", "--app=openrelik_worker_ezexecution.tasks", "worker", "--task-events", "--concurrency=1", "--loglevel=INFO"]