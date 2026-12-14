
from kokoro_service import KokoroService

print("Loading Kokoro model...")

kokoro = KokoroService(language="a")

print("Generating interview question...")

output = kokoro.generate_speech(
    text="Could you please introduce yourself and describe your professional background?",
    output_path="voice_engine/test_speech.wav",
    voice="af_heart",
)

print("Speech generated successfully:", output)
