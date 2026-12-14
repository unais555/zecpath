
from whisper_service import WhisperService

AUDIO_PATH = "voice_engine/test_audio.mp3"

print("Starting MP3 transcription...")

whisper = WhisperService()
transcript = whisper.transcribe(AUDIO_PATH)

print("\nTranscribed text:")
print(transcript)
