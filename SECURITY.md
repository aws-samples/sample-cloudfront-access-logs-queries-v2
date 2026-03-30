# Security Policy

## Reporting a Vulnerability

If you discover a potential security issue in this project, we ask that you notify AWS Security via our [vulnerability reporting page](http://aws.amazon.com/security/vulnerability-reporting/).

Please do **not** create a public GitHub issue for security vulnerabilities.

## Security Best Practices

When deploying this sample:

1. **IAM Permissions**: Review and customize IAM policies to follow the principle of least privilege for your specific use case
2. **Encryption**: Consider using AWS KMS customer-managed keys instead of AWS-managed keys for additional control
3. **VPC Configuration**: The sample deploys Lambda functions in isolated subnets with no internet access
4. **Logging**: Enable AWS CloudTrail and VPC Flow Logs for comprehensive audit trails
5. **Monitoring**: Configure CloudWatch alarms and review logs regularly for suspicious activity
6. **Updates**: Keep dependencies and Lambda runtimes up to date with the latest security patches

## Supported Versions

This project follows AWS CDK and Lambda runtime support lifecycles. Please ensure you're using supported versions of:

- Python 3.13 or later
- AWS CDK v2 (latest)
- AWS Lambda Powertools (latest)

## Security Features

This sample implements several security controls:

- S3 buckets with encryption at rest and SSL enforcement
- VPC isolation for Lambda functions with no internet access
- IAM roles with scoped permissions
- CloudWatch monitoring and alerting
- Dead letter queues for failed executions
- Automated partition cleanup to manage data retention
