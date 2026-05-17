import os
import sys

# Change working directory to LineBot
os.chdir('LineBot')

# Add to path so we can import app
sys.path.append(os.getcwd())

import app

try:
    print("Testing generate_picture_card...")
    filename = app.generate_picture_card("사과")
    print(f"Success! Saved to {filename}")
    
    # Check if file exists
    filepath = os.path.join("static", filename)
    if os.path.exists(filepath):
        print(f"File exists at {filepath}")
    else:
        print(f"File DOES NOT exist at {filepath}")
        
except Exception as e:
    print(f"Error occurred: {e}")
    import traceback
    traceback.print_exc()
