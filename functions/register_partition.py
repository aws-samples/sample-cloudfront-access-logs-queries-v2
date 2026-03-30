# functions/register_partition.py
"""
Lambda function for managing Athena table partitions for CloudFront access logs.

This module handles:
- Creating hourly partitions for CloudFront distribution logs
- Validating input parameters to prevent injection attacks
- Cleaning up old partitions based on retention policy
- Monitoring partition operations via CloudWatch metrics

Environment Variables:
    ATHENA_QUERY_RESULTS_LOCATION: S3 location for Athena query results (s3://bucket/path/)
    ATHENA_WORKGROUP: Athena workgroup name for query execution
    GLUE_TABLE: Glue table name for CloudFront logs
    GLUE_DATABASE: Glue database name
    LOG_RETENTION_DAYS: Number of days to retain logs (31-3650)
    PRIMARY_DISTRIBUTION_ID: Primary CloudFront distribution ID (E followed by 13 alphanumeric)
    ADDITIONAL_DISTRIBUTION_IDS: Optional comma-separated list of additional distribution IDs
"""
import os
import re
import time
from datetime import datetime, timezone, timedelta
from typing import Dict, List, Any
import boto3

from aws_lambda_powertools import Logger, Tracer, Metrics
from aws_lambda_powertools.metrics import MetricUnit

# Buffer days to add to retention period before deleting partitions
PARTITION_CLEANUP_BUFFER_DAYS = 7

# CloudFront distribution ID pattern (E followed by 12-14 alphanumeric characters)
DISTRIBUTION_ID_PATTERN = re.compile(r'^E[A-Z0-9]{12,14}$')

logger = Logger()
tracer = Tracer()
metrics = Metrics(namespace="PartitionManager")

# Initialize clients lazily to avoid import-time errors in tests
_athena_client = None
_glue_client = None


def get_athena_client():
    """Get or create Athena client"""
    global _athena_client
    if _athena_client is None:
        _athena_client = boto3.client('athena')
    return _athena_client


def get_glue_client():
    """Get or create Glue client"""
    global _glue_client
    if _glue_client is None:
        _glue_client = boto3.client('glue')
    return _glue_client


def validate_distribution_id(distribution_id: str) -> bool:
    """
    Validate CloudFront distribution ID format to prevent injection attacks.
    
    CloudFront distribution IDs follow the pattern: E followed by 12-14 alphanumeric characters.
    
    Args:
        distribution_id: The distribution ID to validate
        
    Returns:
        True if valid, False otherwise
        
    Examples:
        >>> validate_distribution_id('E123456789ABCD')
        True
        >>> validate_distribution_id('INVALID')
        False
    """
    if not distribution_id or not isinstance(distribution_id, str):
        return False
    return bool(DISTRIBUTION_ID_PATTERN.match(distribution_id))


def validate_date_component(value: str, min_val: int, max_val: int) -> bool:
    """
    Validate date component is numeric and within acceptable range.
    
    Args:
        value: String representation of date component
        min_val: Minimum acceptable value (inclusive)
        max_val: Maximum acceptable value (inclusive)
        
    Returns:
        True if valid, False otherwise
        
    Examples:
        >>> validate_date_component('2025', 2020, 2100)
        True
        >>> validate_date_component('13', 1, 12)
        False
    """
    try:
        int_val = int(value)
        return min_val <= int_val <= max_val
    except (ValueError, TypeError):
        return False


def validate_s3_bucket_name(bucket_name: str) -> bool:
    """
    Validate S3 bucket name format per AWS naming rules.
    
    AWS S3 bucket names must:
    - Be 3-63 characters long
    - Start and end with lowercase letter or number
    - Contain only lowercase letters, numbers, hyphens, and dots
    - Not be formatted as an IP address
    - Not contain consecutive periods
    
    Args:
        bucket_name: The S3 bucket name to validate
        
    Returns:
        True if valid, False otherwise
        
    Examples:
        >>> validate_s3_bucket_name('my-bucket')
        True
        >>> validate_s3_bucket_name('INVALID')
        False
    """
    if not bucket_name or not isinstance(bucket_name, str):
        return False
    
    # Length check: 3-63 characters
    if not (3 <= len(bucket_name) <= 63):
        return False
    
    # Must start and end with lowercase letter or number
    if not (bucket_name[0].isalnum() and bucket_name[-1].isalnum()):
        return False
    
    # Can only contain lowercase letters, numbers, hyphens, and dots
    if not re.match(r'^[a-z0-9][a-z0-9.-]*[a-z0-9]$', bucket_name):
        return False
    
    # Cannot be formatted as IP address
    if re.match(r'^\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}$', bucket_name):
        return False
    
    # Cannot contain consecutive periods
    if '..' in bucket_name:
        return False
    
    return True


def get_env_vars() -> Dict[str, str]:
    """
    Get and validate required environment variables.
    
    Validates:
    - All required environment variables are present
    - Retention days is between 31 and 3650
    - S3 bucket name follows AWS naming rules
    - Athena results location is properly formatted
    
    Returns:
        Dictionary of validated environment variables
        
    Raises:
        ValueError: If any required variable is missing or invalid
    """
    required_vars = [
        'ATHENA_QUERY_RESULTS_LOCATION',
        'ATHENA_WORKGROUP',
        'GLUE_TABLE',
        'GLUE_DATABASE',
        'LOG_RETENTION_DAYS',
        'PRIMARY_DISTRIBUTION_ID'
    ]

    env_vars = {}
    missing_vars = []

    for var in required_vars:
        value = os.environ.get(var)
        if not value:
            missing_vars.append(var)
        else:
            env_vars[var] = value

    # Check for missing vars before validation
    if missing_vars:
        raise ValueError(
            f"Missing required environment variables: {', '.join(missing_vars)}")

    # Optional additional distribution IDs
    env_vars['ADDITIONAL_DISTRIBUTION_IDS'] = os.environ.get(
        'ADDITIONAL_DISTRIBUTION_IDS', '')

    # Validate retention days
    try:
        retention_days = int(env_vars['LOG_RETENTION_DAYS'])
        if not (31 <= retention_days <= 3650):
            raise ValueError(f"LOG_RETENTION_DAYS must be between 31 and 3650, got {retention_days}")
    except ValueError as e:
        raise ValueError(f"Invalid LOG_RETENTION_DAYS: {e}")

    # Extract and validate bucket name from Athena results location
    athena_location = env_vars.get('ATHENA_QUERY_RESULTS_LOCATION', '')
    if athena_location.startswith('s3://'):
        bucket_name = athena_location.split('/')[2]
        if not validate_s3_bucket_name(bucket_name):
            raise ValueError(f"Invalid S3 bucket name: {bucket_name}")
        env_vars['LOGGING_BUCKET_NAME'] = bucket_name
    else:
        raise ValueError(f"Invalid ATHENA_QUERY_RESULTS_LOCATION format: {athena_location}")

    return env_vars


def get_all_distribution_ids(env_vars: Dict[str, str]) -> List[str]:
    """
    Get list of all CloudFront distribution IDs to process.
    
    Combines primary distribution ID with any additional distribution IDs
    from environment variables. Validates all IDs to prevent injection.
    
    Args:
        env_vars: Dictionary of environment variables
        
    Returns:
        List of validated distribution IDs
        
    Raises:
        ValueError: If any distribution ID has invalid format
    """
    distribution_ids = [env_vars['PRIMARY_DISTRIBUTION_ID']]

    additional = env_vars.get('ADDITIONAL_DISTRIBUTION_IDS', '').strip()
    if additional:
        distribution_ids.extend(
            [dist_id.strip() for dist_id in additional.split(',') if dist_id.strip()])

    # Validate all distribution IDs
    invalid_ids = [dist_id for dist_id in distribution_ids if not validate_distribution_id(dist_id)]
    if invalid_ids:
        raise ValueError(f"Invalid distribution ID format: {invalid_ids}")

    return distribution_ids


@tracer.capture_method
def cleanup_old_partitions() -> None:
    """
    Remove partitions for data older than retention period plus buffer.
    
    Deletes Glue table partitions for log data that exceeds the configured
    retention period plus a 7-day buffer. This helps manage storage costs
    and comply with data retention policies.
    
    Emits CloudWatch metrics:
        - PartitionsDeleted: Count of partitions removed
        - PartitionCleanupErrors: Count of cleanup failures
        
    Raises:
        Exception: If partition deletion fails (logged but not raised)
    """
    env_vars = get_env_vars()
    retention_days = int(env_vars['LOG_RETENTION_DAYS'])
    cutoff_date = datetime.now(
        timezone.utc) - timedelta(days=retention_days + PARTITION_CLEANUP_BUFFER_DAYS)

    glue = get_glue_client()
    
    try:
        partitions_to_delete = []
        next_token = None

        while True:
            params = {
                'DatabaseName': env_vars['GLUE_DATABASE'],
                'TableName': env_vars['GLUE_TABLE']
            }
            if next_token:
                params['NextToken'] = next_token

            response = glue.get_partitions(**params)

            for partition in response['Partitions']:
                values = partition['Values']
                # Values: [distribution_id, year, month, day, hour]
                try:
                    partition_date = datetime(int(values[1]), int(values[2]), int(
                        values[3]), int(values[4]), tzinfo=timezone.utc)
                except (ValueError, IndexError):
                    logger.warning("Skipping partition with unexpected values", extra={"values": values})
                    continue

                if partition_date < cutoff_date:
                    partitions_to_delete.append({'Values': values})

            next_token = response.get('NextToken')
            if not next_token:
                break

        if partitions_to_delete:
            # batch_delete_partition accepts max 25 partitions per call
            for i in range(0, len(partitions_to_delete), 25):
                batch = partitions_to_delete[i:i + 25]
                glue.batch_delete_partition(
                    DatabaseName=env_vars['GLUE_DATABASE'],
                    TableName=env_vars['GLUE_TABLE'],
                    PartitionsToDelete=batch
                )
            metrics.add_metric(
                name="PartitionsDeleted",
                unit=MetricUnit.Count,
                value=len(partitions_to_delete))
            logger.info(
                f"Deleted {
                    len(partitions_to_delete)} partitions older than {
                    retention_days +
                    PARTITION_CLEANUP_BUFFER_DAYS} days")

    except Exception as e:
        logger.exception("Failed to cleanup old partitions")
        metrics.add_metric(
            name="PartitionCleanupErrors",
            unit=MetricUnit.Count,
            value=1)


@tracer.capture_method
def wait_for_query_execution(query_execution_id: str) -> None:
    """
    Wait for Athena query to complete, raise exception if it fails.
    
    Polls Athena query status until it reaches a terminal state (SUCCEEDED,
    FAILED, or CANCELLED). Blocks until completion.
    
    Args:
        query_execution_id: Athena query execution ID to monitor
        
    Raises:
        Exception: If query fails or is cancelled, with reason from Athena
    """
    athena = get_athena_client()
    
    while True:
        response = athena.get_query_execution(
            QueryExecutionId=query_execution_id)
        state = response['QueryExecution']['Status']['State']

        if state == 'SUCCEEDED':
            return  # Success, no need to return complex response
        elif state in ['FAILED', 'CANCELLED']:
            raise Exception(
                f"Query execution failed: {
                    response['QueryExecution']['Status'].get('StateChangeReason')}")

        # Poll Athena query status every 1 second until completion
        time.sleep(1)  # nosemgrep: arbitrary-sleep


@tracer.capture_method
def run_query(query: str) -> None:
    """
    Execute Athena query and wait for completion.
    
    Submits a query to Athena with encryption enabled and waits for it
    to complete. Uses configured workgroup and output location.
    
    Args:
        query: SQL query string to execute
        
    Raises:
        Exception: If query submission or execution fails
    """
    env_vars = get_env_vars()
    athena = get_athena_client()

    params = {
        'QueryString': query,
        'WorkGroup': env_vars['ATHENA_WORKGROUP'],
        'ResultConfiguration': {
            'OutputLocation': env_vars['ATHENA_QUERY_RESULTS_LOCATION'],
            'EncryptionConfiguration': {
                'EncryptionOption': 'SSE_S3'
            }
        }
    }

    response = athena.start_query_execution(**params)
    wait_for_query_execution(response['QueryExecutionId'])


@logger.inject_lambda_context
@tracer.capture_lambda_handler
@metrics.log_metrics
def handler(event: Dict[str, Any], context: Any) -> Dict[str, Any]:
    """
    Lambda handler to create partitions for the next hour.
    
    Creates Glue table partitions for CloudFront access logs for all configured
    distributions. Partitions are created for the next hour to ensure logs are
    queryable as soon as they arrive. Also performs cleanup of old partitions.
    
    Args:
        event: Lambda event dict, may contain:
            - datetime: ISO format datetime string for partition (optional)
        context: Lambda context object with invoked_function_arn
        
    Returns:
        Dict with:
            - statusCode: 200 on success, 500 on error
            - body: Dict with message, distributions, and partition_time
            
    Emits CloudWatch metrics:
        - PartitionsCreated: Count of partitions successfully created
        - PartitionCreationErrors: Count of partition creation failures
        
    Example event:
        {
            "datetime": "2025-09-19T10:00:00Z"  # Optional, defaults to next hour
        }
    """
    try:
        env_vars = get_env_vars()
        distribution_ids = get_all_distribution_ids(env_vars)

        # Get account ID from Lambda context
        account_id = context.invoked_function_arn.split(':')[4]

        # Use provided datetime or calculate next hour
        if event.get('datetime'):
            next_hour = datetime.fromisoformat(
                event['datetime'].replace('Z', '+00:00'))
        else:
            next_hour = datetime.now(timezone.utc) + timedelta(hours=1)

        # Format date components
        year = str(next_hour.year)
        month = f"{next_hour.month:02d}"
        day = f"{next_hour.day:02d}"
        hour = f"{next_hour.hour:02d}"

        # Validate date components
        if not (validate_date_component(year, 2020, 2100) and
                validate_date_component(month, 1, 12) and
                validate_date_component(day, 1, 31) and
                validate_date_component(hour, 0, 23)):
            raise ValueError("Invalid date components")

        partitions_created = 0

        # Create partitions for each distribution
        for distribution_id in distribution_ids:
            partition_info = {
                'year': year,
                'month': month,
                'day': day,
                'hour': hour,
                'distribution_id': distribution_id
            }

            logger.info("Creating partition", extra=partition_info)

            # Create partition statement with correct location matching actual
            # S3 structure (DistributionId first for optimal single-distribution queries)
            s3_location = f"s3://{env_vars['LOGGING_BUCKET_NAME']}/AWSLogs/aws-account-id={account_id}/CloudFront/distributionid={distribution_id}/year={year}/month={month}/day={day}/hour={hour}/"

            create_partition_statement = f"""
            ALTER TABLE {env_vars['GLUE_DATABASE']}.{env_vars['GLUE_TABLE']}
            ADD IF NOT EXISTS
            PARTITION (
                distribution_id = '{distribution_id}',
                year = '{year}',
                month = '{month}',
                day = '{day}',
                hour = '{hour}' )
            LOCATION '{s3_location}';
            """

            # Execute query
            run_query(create_partition_statement)
            partitions_created += 1

            logger.info("Partition created successfully", extra=partition_info)

        metrics.add_metric(
            name="PartitionsCreated",
            unit=MetricUnit.Count,
            value=partitions_created)

        # Cleanup old partitions
        cleanup_old_partitions()

        return {
            'statusCode': 200,
            'body': {
                'message': f'Created {partitions_created} partitions successfully',
                'distributions': distribution_ids,
                'partition_time': {
                    'year': year,
                    'month': month,
                    'day': day,
                    'hour': hour}}}

    except Exception as e:
        metrics.add_metric(
            name="PartitionCreationErrors",
            unit=MetricUnit.Count,
            value=1)
        logger.exception("Failed to create partitions")
        raise
