#!/bin/bash
# Start both Telegram Bot and Internal API

# Start Internal API in background
echo "Starting Internal API on port ${INTERNAL_API_PORT:-8001}..."
python internal_api.py &
API_PID=$!

# Wait a bit for API to start
sleep 2

# Start Telegram Bot in foreground
echo "Starting Telegram Bot..."
python main.py &
BOT_PID=$!

# Function to handle shutdown
shutdown() {
    echo "Shutting down services..."
    kill $API_PID $BOT_PID
    wait $API_PID $BOT_PID
    exit 0
}

# Trap SIGTERM and SIGINT
trap shutdown SIGTERM SIGINT

# Wait for both processes
wait $API_PID $BOT_PID
