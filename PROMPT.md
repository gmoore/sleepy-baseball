Create a python script to translate a file into a text-to-speech mp3.

Use Eleven Labs to do the conversion

Here are Eleven Labs voice ids:

WALT: a4BsmeT8RITKlxlCY9PO
FRITZ: CwhRBWXzGAHq8TQ4Fs17

Your script should:

* Read a file name from ARGV
* Build an mp3 request using the dialog in that file

Here is sample code for accessing the eleven labs API:

```
from elevenlabs import ElevenLabs, DialogueInput

client = ElevenLabs(
    api_key="YOUR_API_KEY",
)

# This generates a single audio file containing the back-and-forth dialogue
audio_generator = client.text_to_dialogue.convert(
    model_id="eleven_v4", # We recommend Eleven v4 for the best quality
    inputs=[
        DialogueInput(
            text="[cheerfully] Knock knock!",
            voice_id="Voice_ID_A" # First speaker
        ),
        DialogueInput(
            text="[curious] Who is there?",
            voice_id="Voice_ID_B" # Second speaker
        ),
        DialogueInput(
            text="An interrupting cow.",
            voice_id="Voice_ID_A"
        )
    ]
)

# You can then write the resulting audio bytes directly to a file
with open("dialogue.mp3", "wb") as f:
    for chunk in audio_generator:
        f.write(chunk)
```