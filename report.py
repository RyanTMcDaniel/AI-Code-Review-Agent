import datetime
import os


def save_report(content, output_path, error=None):
    """Write the review to output_path. Returns the path written.

    output_path is required and per-run -- see main.py. A fixed filename means
    two concurrent or repeated runs overwrite each other's evidence.

    error says why this is not a finished review. It goes at the top, so the
    file cannot be mistaken for one.
    """
    timestamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    parent = os.path.dirname(os.path.abspath(output_path))
    os.makedirs(parent, exist_ok=True)

    with open(output_path, 'w') as f:
        f.write(f'# Code Review Report\n')
        f.write(f'**Generated:** {timestamp}\n\n')
        if error:
            f.write(f'**FAILED: {error}. This is not a finished review.**\n\n')
        f.write(content)

    print(f'Report saved to {output_path}')
    return output_path
