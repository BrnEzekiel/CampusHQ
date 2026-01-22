import base64
import os

def encode_file(file_name):
    if not os.path.exists(file_name):
        print(f"Error: '{file_name}' not found. Please make sure this file is in the same directory.")
        return None
    with open(file_name, "rb") as f:
        return base64.b64encode(f.read()).decode("utf-8")

def main():
    print("Encoding Google credentials...")

    creds_b64 = encode_file("credentials.json")
    if creds_b64:
        print("\n--- GOOGLE_CREDS_BASE64 ---")
        print(creds_b64)
        print("----------------------------\n")

    token_b64 = encode_file("token.json")
    if token_b64:
        print("\n--- GOOGLE_TOKEN_BASE64 ---")
        print(token_b64)
        print("---------------------------\n")

    if creds_b64 and token_b64:
        print("✅ Done. Copy the strings above and save them for the next step.")
    else:
        print("❌ Could not encode one or both files.")

if __name__ == "__main__":
    main()
