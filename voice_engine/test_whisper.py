
from whisper_service import WhisperService

print("Loading Whisper Tiny model...")

whisper = WhisperService()

print("Whisper model loaded successfully!")

# Test 1: Audio file transcription
print("\nTesting audio file transcription...")

transcript = whisper.transcribe("voice_engine/test_audio.mp3")

print("File transcription:")
print(transcript)

# Test 2: Audio bytes transcription
print("\nTesting audio bytes transcription...")

with open("voice_engine/test_audio.mp3", "rb") as audio_file:
    audio_bytes = audio_file.read()

transcript_bytes = whisper.transcribe_bytes(audio_bytes)

print("Bytes transcription:")
print(transcript_bytes)

print("\nWhisper tests completed!")
