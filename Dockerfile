# Multi-stage Docker build for Azure Functions
FROM mcr.microsoft.com/azure-functions/python:4-python3.11 AS base

# Install system dependencies
RUN apt-get update && apt-get install -y \
    gcc \
    libpq-dev \
    && rm -rf /var/lib/apt/lists/*

# Set working directory
WORKDIR /home/site/wwwroot

# Copy requirements first for better caching
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy application code
COPY . .

# Create data directory for document index
RUN mkdir -p data

# Expose port
EXPOSE 80

# Set environment variables
ENV PYTHONPATH=/home/site/wwwroot
ENV PYTHONUNBUFFERED=1

# Run the function app
CMD ["python", "-m", "azure.functions", "host", "start"]