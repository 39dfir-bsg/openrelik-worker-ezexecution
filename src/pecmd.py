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

import pyscca
import yaml
import csv
import json
from pathvalidate import sanitize_filename
from contextlib import contextmanager

from .app import celery

# Task name used to register and route the task to the correct queue.
TASK_NAME = "openrelik-worker-ezexecution.tasks.pecmd"

# Task metadata for registration in the core system.
TASK_METADATA = {
    "display_name": "Eric Zimmerman's PECmd tool",
    "description": "Actually runs python scripts using pyscca like a boss.",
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

@contextmanager
def open_pyscca(path):
    obj = pyscca.open(path)
    try:
        yield obj
    finally:
        obj.close()

@signals.task_prerun.connect
def on_task_prerun(sender, task_id, task, args, kwargs, **_):
    log_root.bind(
        task_id=task_id,
        task_name=task.name,
        worker_name=TASK_METADATA.get("display_name"),
    )

@celery.task(bind=True, name=TASK_NAME, metadata=TASK_METADATA)
def pecmd(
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

    # Extract zip images and run PECmd
    non_config_files = [f for f in input_files if f.get('display_name') != "openrelik-config.zip"]
    if len(non_config_files) != 1:
        logger.error(f"more than one zip file provided to extract (ignoring any openrelik-config.zip files)")
        raise ValueError("Expected exactly one non-config ZIP file to extract")
    
    command = ""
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

        '''Actually run python pyscca to manually parse, PECMD not supported on linux yet
            This is all blatantly stolen from https://github.com/ajread4/prefetcher
        '''

        prefetch_files = [
            file for file in export_directory_path.glob("**/*.pf") if file.is_file()
        ]

        output_file = create_output_file(
            output_path,
            display_name=f"{prefix}Prefetch.csv",
            data_type="openrelik:pecmd:pecmd",
        )

        # create csv file
        csv_fieldnames = ['filename','executable_name', 'run_times', 'num_files', 'files', 'num_volumes', 'volume_information']
        # we will need to sanitize and store run_times, files and volume_information
        with open(output_file.path, 'w', newline='') as csvfile:
            writer = csv.DictWriter(csvfile, fieldnames=csv_fieldnames)
            # write header
            writer.writeheader()
            for prefetch_file in prefetch_files:
                try:
                    with open_pyscca(prefetch_file.as_posix()) as file_pyscca:
                        # Determine and Print the Run Count
                        run_count=int(file_pyscca.get_run_count())

                        # Since prefetch only has the last 8 run times
                        if run_count > 8:
                            run_count=8

                        # Print the Prefetch Run Times
                        store_runtime={}
                        for r in range(0,run_count):
                            store_runtime.update({"Run " + str(r+1) :str(file_pyscca.get_last_run_time(r))})

                        # Determine the Number of Files
                        total_num_files=int(file_pyscca.get_number_of_file_metrics_entries())
                        total_num_volumes=int(file_pyscca.get_number_of_volumes())

                        # Print the Number of File Names
                        store_file_names={}
                        for enum_file in range(0,total_num_files):
                            store_file_names.update({"File " + str(enum_file+1):file_pyscca.get_filename(enum_file)})

                        store_volume_info={}
                        for volume in range(0,total_num_volumes):
                            volume_pyscca=file_pyscca.get_volume_information(volume)
                            store_volume_info.update({"Volume " + str(volume+1):str(volume_pyscca.get_device_path())})
                        
                        # write row (if we can)
                        # ['filename','executable_name', 'run_times', 'num_files', 'files', 'num_volumes', 'volume_information']
                        writer.writerow({'filename': str(prefetch_file.absolute()),
                            'executable_name': file_pyscca.get_executable_filename(),
                            'run_times': json.dumps(store_runtime, ensure_ascii=False),
                            'num_files': total_num_files,
                            'files': json.dumps(store_file_names, ensure_ascii=False),
                            'num_volumes': total_num_volumes,
                            'volume_information': json.dumps(store_volume_info, ensure_ascii=False)})
                # If pyscca is not able to parse the prefetch file
                except OSError:
                    continue

        # output our file
        output_files.append(output_file.to_dict())

        '''Uncomment this if PECmd is ever supported on Linux and delete above'''

        # # -d %sourceDirectory% --csv %destinationDirectory%
        # command = [
        #     "dotnet",
        #     "/pecmd/PECmd.dll",
        #     "-d",
        #     export_directory_path,
        #     "--csv",
        #     output_path,
        #     "--csvf",
        #     "pecmdoutput.csv",
        #     "--mp",
        #     "-q",
        # ]

        # INTERVAL_SECONDS = 2
        # process = subprocess.Popen(command)
        # while process.poll() is None:
        #     self.send_event("task-progress", data=None)
        #     time.sleep(INTERVAL_SECONDS)

        # extracted_files = [
        #     file for file in Path(output_path).glob("**/pecmdoutput*.csv") if file.is_file()
        # ]

        # for file in extracted_files:
        #     output_file = create_output_file(
        #         output_path,
        #         display_name=f"{prefix}PECmd_{file.name}",
        #         data_type="openrelik:pecmd:pecmd",
        #     )
        #     # link file to location of new output_file
        #     os.link(file.absolute(), output_file.path)
        #     # output our file
        #     output_files.append(output_file.to_dict())

        # Clean up the export directory
        shutil.rmtree(export_directory)

    return create_task_result(
        output_files=output_files,
        workflow_id=workflow_id,
        command=" ".join(command),
    )
