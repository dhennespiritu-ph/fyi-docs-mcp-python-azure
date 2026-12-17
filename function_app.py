"""Azure Functions Python v2 model - ASGI entry point."""

import os
import sys

# Ensure the project root is in the path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import azure.functions as func

# Import the ASGI app
from functions.http_trigger.mcp_asgi import app

# Create FunctionApp with ASGI handler
func_app = func.AsgiFunctionApp(app=app, http_auth_level=func.AuthLevel.ANONYMOUS)