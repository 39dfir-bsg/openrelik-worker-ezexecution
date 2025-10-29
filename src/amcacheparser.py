import os
import shutil
import subprocess
import time
from uuid import uuid4
from pathlib import Path

from celery import signals
from celery.utils.log import get_task_logger

from openrelik_common.logging import Logger
from openrelik_worker_common.archive_utils import extract_archive
from openrelik_worker_common.file_utils import create_output_file
from openrelik_worker_common.task_utils import create_task_result, get_input_files

import yaml
from pathvalidate import sanitize_filename

from .app import celery

# Task name used to register and route the task to the correct queue.
TASK_NAME = "openrelik-worker-ezexecution.tasks.amcacheparser"

# Task metadata for registration in the core system.
TASK_METADATA = {
    "display_name": "Eric Zimmerman's AmcacheParser tool",
    "description": "Runs Eric Zimmerman's AmcacheParser application against AmCache hives included in filetree consistent archives (like KAPE .zip images).",
    "task_config": [
        {
            "name": "archive_password",
            "label": "Password for the input archives",
            "description": "The password needed to extract the input archives",
            "type": "text",
            "required": False,
        },
    ],
}

log_root = Logger()
logger = log_root.get_logger(__name__, get_task_logger(__name__))


@signals.task_prerun.connect
def on_task_prerun(sender, task_id, task, args, kwargs, **_):
    log_root.bind(
        task_id=task_id,
        task_name=task.name,
        worker_name=TASK_METADATA.get("display_name"),
    )

@celery.task(bind=True, name=TASK_NAME, metadata=TASK_METADATA)
def amcacheparser(
    self,
    pipe_result=None,
    input_files=[],
    output_path=None,
    workflow_id=None,
    task_config={},
) -> str:

    log_root.bind(workflow_id=workflow_id)
    logger.info(f"Starting {TASK_NAME} for workflow {workflow_id}")

    output_files = []
    input_files = get_input_files(pipe_result, input_files or [])
    task_files = []
    command_string = ""
    archive_password = task_config.get("archive_password", None)
    if not input_files:
        return create_task_result(
            output_files=output_files,
            workflow_id=workflow_id,
            command="",
        )

    # Support openrelik-config.zip -> .openrelik-config
    prefix = ""
    # Extract openrelik-config.zip
    if (config_item := next((f for f in input_files if f.get('display_name') == "openrelik-config.zip"), None)):
        log_file = create_output_file(
            output_path,
            display_name=f"extract_archives_{config_item.get('display_name')}.log",
        )
        try:
            (command_string, export_directory) = extract_archive(
                config_item, output_path, log_file.path, ["*.openrelik-config"], archive_password
            )
        except Exception as e:
            logger.error(f"extract_archive on openrelik-config.zip failed: {e}")
            raise
        
        logger.info(f"Executed extract_archive command: {command_string}")

        if os.path.isfile(log_file.path):
            task_files.append(log_file.to_dict())

        export_directory_path = Path(export_directory)
        extracted_files = [
            file for file in export_directory_path.glob("**/*") if file.is_file()
        ]
        config_item = next((f for f in extracted_files if f.name == ".openrelik-config"), None)
        if config_item:
            try:
                with open(config_item.absolute(), "r", encoding="utf-8") as f:
                    config_data = yaml.safe_load(f)

                if isinstance(config_data, dict) and "hostname" in config_data:
                    raw_hostname = str(config_data["hostname"]).strip()
                    prefix = f"{sanitize_filename(raw_hostname)}_"
                else:
                    logger.info("No 'hostname' key found in .openrelik-config file.")

            except yaml.YAMLError:
                logger.error(".openrelik-config is not a valid YAML file.")
            except Exception as e:
                logger.error(f"Error reading .openrelik-config: {e}")
                    # Pass through .openrelik-config as an output
            config_passthrough_file = create_output_file(
                output_path,
                display_name=config_item.name,
                data_type="openrelik:openrelik-config:openrelik-config",
            )
            # link file to location of new output_file
            os.link(config_item.absolute(), config_passthrough_file.path)
            # output our file
            output_files.append(config_passthrough_file.to_dict())

    # Extract zip images and run AmcacheParser
    non_config_files = [f for f in input_files if f.get('display_name') != "openrelik-config.zip"]
    if len(non_config_files) != 1:
        logger.error(f"more than one zip file provided to extract (ignoring any openrelik-config.zip files)")
        raise ValueError("Expected exactly one non-config ZIP file to extract")
    
    for input_file in non_config_files:
        log_root.bind(input_file=input_file)
        logger.info(f"Processing {input_file}")

        log_file = create_output_file(
            output_path,
            display_name=f"extract_archives_{input_file.get('display_name')}.log",
        )

        try:
            (command_string, export_directory) = extract_archive(
                input_file, output_path, log_file.path, [], archive_password
            )
        except Exception as e:
            logger.error(f"extract_archive failed: {e}")
            raise
        
        logger.info(f"Executed extract_archive command: {command_string}")

        if os.path.isfile(log_file.path):
            task_files.append(log_file.to_dict())

        export_directory_path = Path(export_directory)
        cache_files = [
            file for file in export_directory_path.glob("**/Amcache.hve") if file.is_file()
        ]

        command = ""
        for cache_file in cache_files:
            output_file = create_output_file(
                output_path,
                display_name=f"{prefix}AmcacheParser_output.csv",
                data_type="openrelik:amcacheparser:amcacheparser",
            )

            # Run once per file path found by glob
            command = [
                "dotnet",
                "/amcacheparser/AmcacheParser.dll",
                "-f",
                cache_file.absolute().as_posix(),
                "--csv",
                output_path,
                "--csvf",
                "output.csv",
                "-i",
                "--mp",
            ]

            INTERVAL_SECONDS = 2
            process = subprocess.Popen(command)
            while process.poll() is None:
                self.send_event("task-progress", data=None)
                time.sleep(INTERVAL_SECONDS)

            extracted_files = [
            file for file in Path(output_path).glob("**/output*.csv") if file.is_file()
            ]

            for file in extracted_files:
                output_file = create_output_file(
                    output_path,
                    display_name=f"{prefix}AmcacheParser_{file.name}",
                    data_type="openrelik:amcacheparser:amcacheparser",
                )
                # link file to location of new output_file
                os.link(file.absolute(), output_file.path)
                # output our file
                output_files.append(output_file.to_dict())

        # Clean up the export directory
        shutil.rmtree(export_directory)

    return create_task_result(
        output_files=output_files,
        workflow_id=workflow_id,
        command=" ".join(command),
    )
