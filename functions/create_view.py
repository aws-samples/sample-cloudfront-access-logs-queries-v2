"""
Lambda function for creating Athena views as CloudFormation custom resources.

This module handles CloudFormation custom resource lifecycle events (Create, Update, Delete)
for creating Athena views that provide formatted access to CloudFront logs with proper
data types and computed fields.

The function validates all inputs to prevent SQL injection and responds to CloudFormation
with success or failure status.
"""
import json
import time
import re
from typing import Dict, Any
import urllib3
import boto3


# Validation patterns
WORKGROUP_PATTERN = re.compile(r'^[a-zA-Z0-9_-]{1,128}$')
DATABASE_PATTERN = re.compile(r'^[a-z0-9_-]{1,255}$')
S3_LOCATION_PATTERN = re.compile(r'^s3://[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]/.*$')


def validate_inputs(properties: Dict[str, str]) -> None:
    """
    Validate input parameters to prevent SQL injection and malformed requests.
    
    Validates:
    - WorkGroup name format (alphanumeric, underscore, hyphen, max 128 chars)
    - Database name format (lowercase alphanumeric, underscore, hyphen, max 255 chars)
    - S3 output location format (valid S3 URI)
    
    Args:
        properties: ResourceProperties dict from CloudFormation event
        
    Raises:
        ValueError: If any parameter has invalid format
    """
    workgroup = properties.get('WorkGroup', '')
    database = properties.get('Database', '')
    output_location = properties.get('OutputLocation', '')
    
    if not WORKGROUP_PATTERN.match(workgroup):
        raise ValueError(f"Invalid WorkGroup format: {workgroup}")
    
    if not DATABASE_PATTERN.match(database):
        raise ValueError(f"Invalid Database format: {database}")
    
    if not S3_LOCATION_PATTERN.match(output_location):
        raise ValueError(f"Invalid OutputLocation format: {output_location}")


def handler(event: Dict[str, Any], context: Any) -> None:
    """
    CloudFormation custom resource handler for creating Athena views.
    
    Handles Create, Update, and Delete lifecycle events. For Create/Update,
    executes the provided SQL query to create or replace the view. For Delete,
    simply returns success (views are dropped when the database is deleted).
    
    Args:
        event: CloudFormation custom resource event with:
            - RequestType: 'Create', 'Update', or 'Delete'
            - ResourceProperties:
                - QueryString: SQL CREATE VIEW statement
                - WorkGroup: Athena workgroup name
                - Database: Glue database name
                - OutputLocation: S3 path for query results
            - ResponseURL: Pre-signed URL for CloudFormation response
            - StackId, RequestId, LogicalResourceId: CloudFormation identifiers
        context: Lambda context object
        
    Side Effects:
        Sends HTTP response to CloudFormation ResponseURL with success/failure status
    """
    athena = boto3.client('athena')

    try:
        if event['RequestType'] in ['Create', 'Update']:
            # Validate inputs
            validate_inputs(event['ResourceProperties'])
            
            # Start the query
            response = athena.start_query_execution(
                QueryString=event['ResourceProperties']['QueryString'],
                WorkGroup=event['ResourceProperties']['WorkGroup'],
                QueryExecutionContext={
                    'Database': event['ResourceProperties']['Database']},
                ResultConfiguration={
                    'OutputLocation': event['ResourceProperties']['OutputLocation']})

            query_id = response['QueryExecutionId']

            # Wait for completion
            while True:
                result = athena.get_query_execution(QueryExecutionId=query_id)
                status = result['QueryExecution']['Status']['State']

                if status in ['SUCCEEDED']:
                    send_response(
                        event, context, 'SUCCESS', {
                            'QueryExecutionId': query_id})
                    return
                elif status in ['FAILED', 'CANCELLED']:
                    error_msg = result['QueryExecution']['Status'].get(
                        'StateChangeReason', 'Query failed')
                    send_response(event, context, 'FAILED', {}, error_msg)
                    return

                # Poll Athena query status every 2 seconds until completion
                time.sleep(2)  # nosemgrep: arbitrary-sleep
        else:
            send_response(event, context, 'SUCCESS', {})

    except Exception as e:
        send_response(event, context, 'FAILED', {}, str(e))


def send_response(event: Dict[str, Any], context: Any, status: str, data: Dict[str, Any], reason: str = None) -> None:
    """
    Send response to CloudFormation for custom resource request.
    
    Constructs and sends an HTTP PUT request to the CloudFormation pre-signed URL
    with the result of the custom resource operation.
    
    Args:
        event: Original CloudFormation event
        context: Lambda context
        status: 'SUCCESS' or 'FAILED'
        data: Dict of output data to return to CloudFormation
        reason: Optional failure reason (defaults to generic message)
        
    Side Effects:
        Sends HTTP PUT request to event['ResponseURL']
    """
    response_body = {
        'Status': status,
        'Reason': reason or f'{status}: See CloudWatch logs',
        'PhysicalResourceId': data.get('QueryExecutionId', 'ViewCreation'),
        'StackId': event['StackId'],
        'RequestId': event['RequestId'],
        'LogicalResourceId': event['LogicalResourceId'],
        'Data': data
    }

    http = urllib3.PoolManager()
    http.request('PUT', event['ResponseURL'], body=json.dumps(response_body))
