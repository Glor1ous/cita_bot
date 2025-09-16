# setup.sh
#!/bin/bash

echo "🚀 Setting up CITA Bot..."

# Check if Docker is installed
if ! command -v docker &> /dev/null; then
    echo "❌ Docker is not installed. Please install Docker first."
    exit 1
fi

# Check if Docker Compose is installed
if ! command -v docker-compose &> /dev/null; then
    echo "❌ Docker Compose is not installed. Please install Docker Compose first."
    exit 1
fi

# Create .env file if it doesn't exist
if [ ! -f .env ]; then
    echo "📝 Creating .env file from template..."
    cp .env.example .env
    echo "⚠️  Please edit .env file with your actual configuration before running the bot!"
    echo "📄 Required fields:"
    echo "   - TELEGRAM_TOKEN: Get from @BotFather"
    echo "   - ADMIN_CHAT_ID: Your Telegram chat ID"
    echo "   - PROXY_PROVIDER_API: Spanish proxy provider API"
    echo "   - SMS_PROVIDER_API: Spanish SMS provider API"
    exit 1
fi

# Create necessary directories
echo "📁 Creating directories..."
mkdir -p logs
mkdir -p reports

# Build and start services
echo "🔨 Building Docker images..."
docker-compose build

echo "🚀 Starting services..."
docker-compose up -d

# Wait for services to start
echo "⏳ Waiting for services to start..."
sleep 10

# Check if services are running
if docker-compose ps | grep -q "Up"; then
    echo "✅ CITA Bot is running successfully!"
    echo "📊 Check logs: docker-compose logs -f cita-bot"
    echo "🛑 Stop bot: docker-compose down"
else
    echo "❌ Failed to start services. Check logs: docker-compose logs"
    exit 1
fi
